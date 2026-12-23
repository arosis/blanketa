"""Code of the pages in ui/ run in Node.js on the answers the engine and the hosts give."""
import json
import re
import unittest

from support import needs_node, run_in_node, run_ui_scripts, ui_source

import desktop


@needs_node
class SavingAsPdf(unittest.TestCase):
    """Runs the saving of ui/shell.js: the host makes the PDF, a page without a host prints."""
    SCRIPT = """
    const window = globalThis, calls = [];
    const queue = Promise.resolve(), FILE = 'zadost.zfo', pageData = {folder: '/formulare'};
    const print = () => calls.push('print');
    const native = process.argv[1] === 'host' ? {postMessage: message => calls.push(message)} : null;
    %s
    savePdf(...JSON.parse(process.argv[2])).then(() => console.log(JSON.stringify(calls)));
    """

    def saved(self, host, *args):
        function = re.search(r"const savePdf = .*?\n  \};", ui_source("shell.js"), re.S).group(0)
        return json.loads(run_in_node(self.SCRIPT % function, host, json.dumps(args)))

    def test_the_host_saves_the_pdf_named_after_the_form_into_its_folder(self):
        self.assertEqual(self.saved("host"), [{"action": "savePdf", "name": "zadost.pdf", "folder": "/formulare"}])

    def test_the_name_the_form_script_gives_wins(self):
        self.assertEqual(self.saved("host", "Zadost_nepodepsany.pdf")[0]["name"], "Zadost_nepodepsany.pdf")

    def test_a_page_without_a_host_prints(self):
        self.assertEqual(self.saved("none"), ["print"])

    def test_the_menu_and_the_form_script_reach_the_saving(self):
        page = ui_source("shell.js")
        self.assertIn("'save-pdf': () => savePdf()", page)
        self.assertIn("if (result.savePdf) savePdf(result.savePdf.name);", page)

    def test_the_save_button_offers_saving_as_pdf(self):
        save_menu = re.search(r'data-menu-list="save".*?</div>', ui_source("shell.html"), re.S).group(0)
        self.assertIn('<button data-action="save-pdf">Uložit jako PDF…</button>', save_menu)


@needs_node
class PdfFailure(unittest.TestCase):
    """Runs the failure report of ui/shell.js: the host gives a reason only when it knows one."""
    SCRIPT = """
    const window = globalThis;
    const setStatus = text => console.log(JSON.stringify(text));
    %s
    zfoPdfFailed(...JSON.parse(process.argv[1]));
    """

    def status(self, *args):
        line = re.search(r"window\.zfoPdfFailed = .*?\n  \};\n", ui_source("shell.js"), re.S).group(0)
        return json.loads(run_in_node(self.SCRIPT % line, json.dumps(args)))

    def test_a_failure_without_a_reason_says_it_once(self):
        self.assertEqual(self.status(), "PDF se nepodařilo uložit.")

    def test_a_failure_with_a_reason_names_it(self):
        self.assertEqual(self.status("Disk je plný."), "PDF se nepodařilo uložit: Disk je plný.")


@needs_node
class SignatureReplacementNotice(unittest.TestCase):
    """Runs the button answers of ui/shell.html: a change of the data shows that the data signature will be replaced."""
    SCRIPT = """
    const window = globalThis;
    let changed = false, ready = true, notices = 0;
    const renderSignatures = () => notices++;
    const queue = Promise.resolve(), document = {getElementsByName: () => []}, calls = [];
    for (const name of ['gtk_handler_start', 'gtk_handler_finished', 'send', 'set_inputs_init_values', 'redrawSections',
                        'calc_repeatable_sections', 'set_readonly_inputs', 'set_multiswitch_controls', 'setStatus', 'alert',
                        'focusField']) window[name] = () => calls.push(name);
    const showCheck = (problems, scripts = []) => calls.push(scripts.length ? 'showCheck saying it is not complete' : 'showCheck');
    const clearCheck = ({keepStatus}) => calls.push(keepStatus ? 'clearCheck keeping the status' : 'clearCheck');
    const plainTextOf = text => text;
    const print = () => calls.push('print');
    const offerDocument = ({url}) => calls.push(`offerDocument ${url}`);
    %s
    eval(process.argv[1]);
    queue.then(() => console.log(JSON.stringify({notices, calls})));
    """
    ANSWER = {"values": {}, "changed": False, "messages": [], "notices": [], "focus": None, "problems": []}

    def page_after(self, call):
        page = ui_source("shell.js")
        parts = [re.search(pattern, page, re.S).group(0) for pattern in (
            r"const noteChange = .*?\n  \};", r"window\.perform_click_action_callback = .*?\n  \};",
            r"window\.form_script_callback = .*?\n  \};", r"window\.data_changed_callback = .*?;\n")]
        script = self.SCRIPT % "\n".join(parts)
        return json.loads(run_in_node(script, call))

    def notices_after(self, call):
        return self.page_after(call)["notices"]

    def test_xpath_button_that_changed_the_data(self):
        self.assertEqual(self.notices_after('perform_click_action_callback({changed: true})'), 1)
        self.assertEqual(self.notices_after('perform_click_action_callback({changed: false})'), 0)

    def test_script_button_that_changed_the_data(self):
        changed = {**self.ANSWER, "changed": True}
        self.assertEqual(self.notices_after(f"form_script_callback({json.dumps(changed)})"), 1)
        self.assertEqual(self.notices_after(f"form_script_callback({json.dumps(self.ANSWER)})"), 0)

    def test_notice_is_drawn_once(self):
        self.assertEqual(self.notices_after('perform_click_action_callback({changed: true}); perform_click_action_callback({changed: true})'), 1)

    def test_engine_answer_that_the_data_changed(self):
        self.assertEqual(self.notices_after('data_changed_callback()'), 1)

    def test_a_check_that_found_nothing_clears_the_earlier_one(self):
        calls = lambda answer: self.page_after(f"form_script_callback({json.dumps({**self.ANSWER, **answer})})")["calls"]
        self.assertIn("clearCheck", calls({}))
        self.assertIn("clearCheck keeping the status", calls({"notices": ["Adresy nebyly ověřeny."]}))
        self.assertFalse({"clearCheck", "showCheck"} & set(calls({"problems": None})))
        fault = [{"field": "a", "index": 0, "kind": "form", "message": "F001"}]
        self.assertIn("showCheck", calls({"problems": fault}))
        self.assertIn("showCheck saying it is not complete", calls({"problems": fault, "scripts": ["podmínka"]}))

    def test_a_form_that_shows_itself_as_pdf_prints_the_page(self):
        calls = lambda answer: self.page_after(f"form_script_callback({json.dumps({**self.ANSWER, **answer})})")["calls"]
        self.assertIn("print", calls({"print": True}))
        self.assertNotIn("print", calls({}))

    def test_a_form_that_shows_a_document_on_the_web_offers_it(self):
        calls = lambda answer: self.page_after(f"form_script_callback({json.dumps({**self.ANSWER, **answer})})")["calls"]
        self.assertIn("offerDocument https://mpsv.gov.cz/n.pdf", calls({"open": {"url": "https://mpsv.gov.cz/n.pdf", "question": "Otevřít?"}}))

    def test_the_offered_document_opens_only_when_the_user_agrees(self):
        offer = re.search(r"const offerDocument = .*?\n  \};", ui_source("shell.js"), re.S).group(0)
        script = """const window = globalThis, seen = [];
        const setStatus = text => seen.push(`status ${text}`);
        window.zfoOpenUrl = url => seen.push(`open ${url}`);
        %s
        for (const answer of [true, false]) {
          globalThis.confirm = question => { seen.push(`confirm ${question}`); return answer; };
          offerDocument({url: 'https://mpsv.gov.cz/n.pdf', question: 'Otevřít?'});
        }
        console.log(JSON.stringify(seen));""" % offer
        self.assertEqual(json.loads(run_in_node(script, "")), [
            "confirm Otevřít?", "open https://mpsv.gov.cz/n.pdf",
            "confirm Otevřít?", "status Dokument se neotevřel, otevření jste nepotvrdili."])

    def test_buttons_of_a_form_send_the_files_the_user_chose(self):
        page = ui_source("shell.js")
        parts = [re.search(pattern, page, re.S).group(0) for pattern in (
            r"const chooseFiles = .*?\n  \};", r"const chooseFile = .*?;\n", r"const MAX_ATTACHED_BYTES = .*?;\n",
            r"const contentInBase64 = .*?\n  \}\);", r"const chosenFile = .*?\n  \};", r"window\.run_form_button = .*?\n  \};",
            r"window\.attach_files_to_list = .*?\n  \}\);")]
        script = """const window = globalThis, sent = [], statuses = [];
        const send = message => sent.push(JSON.parse(message).data), setStatus = text => statuses.push(text), get_parent_repe = () => '';
        let chosen = [];
        class FileReader {
          addEventListener(name, listener) { this[name] = listener; }
          readAsDataURL(file) { this.result = 'data:application/pdf;base64,' + file.base64; this.load(); }
        }
        const document = {createElement: () => ({addEventListener(name, listener) { this.listener = listener; },
                                                 click() { this.files = chosen; return this.listener(); }})};
        %s
        (async () => {
          window.run_form_button({dataset: {formButton: '2'}});
          chosen = [{name: 'Plná moc.pdf', size: 7, base64: 'JVBERi0='}];
          window.run_form_button({dataset: {formButton: '3', formUpload: '.pdf'}});
          await new Promise(resolve => setTimeout(resolve, 10));
          chosen = [{name: 'a.pdf', size: 7, base64: 'QQ=='}, {name: 'velky.pdf', size: MAX_ATTACHED_BYTES + 1, base64: 'Qg=='}, {name: 'c.png', size: 7, base64: 'Qw=='}];
          window.attach_files_to_list({dataset: {fileList: '0', formUpload: '.pdf,.png'}});
          await new Promise(resolve => setTimeout(resolve, 50));
          console.log(JSON.stringify({sent, statuses}));
        })();""" % "\n".join(parts)
        result = json.loads(run_in_node(script, ""))
        self.assertEqual(result["sent"], [{"button": 2, "repe": ""},
                                          {"button": 3, "repe": "", "upload": {"name": "Plná moc.pdf", "content": "JVBERi0="}},
                                          {"file_list": 0, "repe": "", "attach": {"name": "a.pdf", "content": "QQ=="}},
                                          {"file_list": 0, "repe": "", "attach": {"name": "c.png", "content": "Qw=="}}])
        self.assertEqual(result["statuses"], ["Soubor je větší než 17\u00a0MB, formulář ho nepřijme."])

    def test_a_stopped_button_says_what_did_not_happen_and_what_to_do(self):
        page = ui_source("shell.js")
        parts = [re.search(pattern, page, re.S).group(0) for pattern in (
            r"const SERVER_OF_THE_OFFICE_REFUSED = .*?;\n", r"const ATTACHMENTS_REFUSED = .*?;\n", r"const SUBFORMS_REFUSED = .*?;\n",
            r"const SIGNING_BY_THE_FORM_REFUSED = .*?;\n", r"const REFUSAL_EXPLANATIONS = .*?\n  \]\);", r"const functionOfRefusal = .*?;\n", r"const refusalText = .*?;\n")]
        script = "%s\nconsole.log(JSON.stringify(process.argv.slice(1).map(refusalText)));" % "\n".join(parts)
        send, sign, attach, unknown, inherited = json.loads(run_in_node(
            script, "SendData", "ChooseCertEx", "element.SetBinData", "document.Neznama", "constructor"))
        self.assertIn("ze serveru úřadu", send)
        self.assertIn("datovou schránkou", send)
        self.assertIn("Podepsat a\u00a0uložit", sign)
        self.assertIn("Přílohy", attach)
        self.assertEqual(unknown, "Tuto akci formuláře Blanketa neumí provést (document.Neznama). Data zůstala beze změny.")
        self.assertEqual(inherited, "Tuto akci formuláře Blanketa neumí provést (constructor). Data zůstala beze změny.")
        for text in (send, sign, attach):
            self.assertTrue(text.endswith(" Data zůstala beze změny."))
            self.assertNotIn("Tuto akci", text)
        stops_of_published_forms = ("SendData", "VariantToBase64", "Base64ToVariant", "element.GetUploadedFileData", "element.SetBinData",
                                    "document.SetSubformResult", "document.OpenSubform", "ChooseCertEx", "tisk prázdného formuláře")
        signing_through_the_document = ("document.ChooseCert", "document.SignData", "document.PrepareSignature", "document.FinalizeSignature")
        for name, text in zip(stops_of_published_forms + signing_through_the_document,
                              json.loads(run_in_node(script, *stops_of_published_forms, *signing_through_the_document)), strict=True):
            with self.subTest(name):
                self.assertNotIn("Tuto akci", text)
        self.assertEqual(json.loads(run_in_node(script, "document.ChooseCert", "ChooseCertEx")), [sign, sign])

    def test_script_answer_refreshes_every_copy_of_the_sections(self):
        # result.values names a field only by its bind; the values of the second and further copies come with the refresh.
        self.assertIn("calc_repeatable_sections", self.page_after(f"form_script_callback({json.dumps(self.ANSWER)})")["calls"])


@needs_node
class SwitchedPartsOnThePage(unittest.TestCase):
    """Runs the answer that shows and hides the parts of a switch on ui/shell.html: the engine names the parts to show."""
    SCRIPT = """
    const window = globalThis;
    let finished = 0;
    const gtk_handler_finished = () => finished++;
    const parts = Object.fromEntries(['', '2', '3'].map(value => [`div-krok-${value}`, {tagName: 'DIV', style: {display: ''}}]));
    const elementsNamed = name => parts[name] ? [parts[name]] : [];
    const $ = part => ({show: () => { part.style.display = ''; }, hide: () => { part.style.display = 'none'; }});
    %s
    window.set_multiswitch_controls_callback({data: [{bindref: 'krok', cases: ['', '2', '3'], shown: JSON.parse(process.argv[1])}]});
    console.log(JSON.stringify({finished, shown: Object.keys(parts).filter(name => parts[name].style.display !== 'none')}));
    """

    def shown_after(self, shown):
        answer = re.search(r"window\.set_multiswitch_controls_callback = .*?\n  \};", ui_source("shell.js"), re.S).group(0)
        return json.loads(run_in_node(self.SCRIPT % answer, json.dumps(shown)))

    def test_only_the_parts_the_engine_names_are_shown(self):
        for shown, parts in ((["2"], ["div-krok-2"]), ([], []), ([""], ["div-krok-"]), (["", "2", "3"], ["div-krok-", "div-krok-2", "div-krok-3"])):
            with self.subTest(shown):
                self.assertEqual(self.shown_after(shown), {"finished": 1, "shown": parts})


@needs_node
class FieldLabelsOnThePage(unittest.TestCase):
    """Runs the field labels of ui/shell.js that head the help and the check: the text the user sees at the field."""
    SCRIPT = """
    const FIELD = null;
    const row = (...texts) => {
      const element = {cells: []};
      element.cells = texts.map(text => ({textContent: text ?? '', querySelector: () => text === FIELD ? {} : null, parentElement: element}));
      element.cells.forEach((cell, index) => {
        cell.previousElementSibling = element.cells[index - 1] ?? null;
        cell.nextElementSibling = element.cells[index + 1] ?? null;
      });
      return element;
    };
    const table = rows => { rows.forEach((element, index) => { element.previousElementSibling = rows[index - 1] ?? null; }); return rows; };
    const field = (type, cell) => ({type, name: 'Data.Zadatel.ZadostPodava.ZadostPodava', closest: () => cell});
    %s
    const [heading, boxes] = table([row('Žádost podává', '', ''), row('', '', 'zástupce žadatele')]);
    const [left] = table([row('Požaduji', '', 'nepožaduji uvést symbol')]);
    const [units] = table([row('Částka', '', 'Kč')]);
    const [titled, bare] = table([row('', 'Datum narození'), row('', '')]);
    const [alone] = table([row('', '')]);
    const [pair] = table([row(FIELD, '', FIELD, 'ne')]);
    console.log(JSON.stringify([
      fieldHeading(field('checkbox', boxes.cells[1])), fieldHeading(field('checkbox', left.cells[1])),
      fieldHeading(field('radio', left.cells[1])), fieldHeading(field('text', units.cells[1])), fieldHeading(field('text', bare.cells[1])),
      fieldHeading(field('checkbox', alone.cells[1])), fieldHeading(field('text', null)), labelFor(field('text', null)),
      fieldHeading(field('checkbox', pair.cells[0])), shortOneLine('a'.repeat(100)).length, shortOneLine('  krátký\\n popisek '),
    ]));
    """

    def labels(self):
        code = re.search(r"  const UNLABELLED_FIELD = .*?\n  const fieldHeading = .*?;\n", ui_source("shell.js"), re.S).group(0)
        return json.loads(run_in_node(self.SCRIPT % code))

    def test_a_check_box_is_labelled_by_the_text_to_its_right(self):
        self.assertEqual(self.labels()[:3], ["zástupce žadatele", "nepožaduji uvést symbol", "nepožaduji uvést symbol"])

    def test_other_fields_are_labelled_from_the_left_then_from_above(self):
        self.assertEqual(self.labels()[3:5], ["Částka", "Datum narození"])

    def test_a_field_without_any_label_never_shows_its_internal_name(self):
        self.assertEqual(self.labels()[5:8], ["Pole bez popisku", "Pole bez popisku", ""])

    def test_the_label_of_another_field_is_not_taken(self):
        self.assertEqual(self.labels()[8], "Pole bez popisku")

    def test_a_long_label_is_shortened_with_an_ellipsis(self):
        self.assertEqual(self.labels()[9:], [90, "krátký popisek"])


@needs_node
class StatusAfterStoredValuesOnThePage(unittest.TestCase):
    """Runs window.send of ui/shell.js: a refused value stays in the status line until that field stores a good one."""
    SCRIPT = """
    const window = globalThis, SESSION = 's1', INFO_MESSAGE = 'info', ready = true, GlobalVars = {handlers_active: 0};
    const status = {textContent: 'Formulář je připraven'}, setStatus = text => { status.textContent = text; };
    const fitPage = () => {}, noteChange = () => {}, gtk_handler_finished = () => {};
    class DOMParser { parseFromString(text) { return {body: {textContent: text}}; } }
    const tasks = [], enqueue = task => tasks.push(task), shown = [];
    const answers = [];
    const fetch = async () => ({ok: true, json: async () => answers.shift()});
    %s
    const refusal = [{type: 'gtk', info_area: 'message_area', info_type: 'error', data: {to_display: 'PSČ má pět číslic'}}];
    const store = (field, repe, answer) => {
      answers.push(answer);
      send(JSON.stringify({type: 'store_val', data: {field, value: 'x', repe, input_id: field}}));
    };
    for (const [field, repe, refused, before] of JSON.parse(process.argv[1])) {
      if (before) tasks.push(async () => setStatus(before));
      store(field, repe, refused ? refusal : []);
      tasks.push(async () => shown.push(status.textContent));
    }
    (async () => { for (const task of tasks) await task(); console.log(JSON.stringify(shown)); })();
    """

    def statuses(self, *stores):
        code = re.search(r"  const REFRESHES = .*?\n  window\.send = .*?\n  \};\n", ui_source("shell.js"), re.S).group(0)
        return json.loads(run_in_node(self.SCRIPT % code, json.dumps(stores)))

    def test_a_good_value_clears_the_refusal_of_that_field(self):
        self.assertEqual(self.statuses(["psc", "", True, None], ["psc", "", False, None]), ["PSČ má pět číslic", ""])

    def test_a_good_value_leaves_the_status_line_alone_otherwise(self):
        self.assertEqual(self.statuses(["jmeno", "", False, None]), ["Formulář je připraven"])
        self.assertEqual(self.statuses(["psc", "", True, None], ["jmeno", "", False, None], ["psc", "sekce-rep-2", False, None]),
                         ["PSČ má pět číslic"] * 3)
        self.assertEqual(self.statuses(["psc", "", True, None], ["psc", "", False, "Obnovena výchozí hodnota pole PSČ"]),
                         ["PSČ má pět číslic", "Obnovena výchozí hodnota pole PSČ"])


@needs_node
class FieldFormatsOnThePage(unittest.TestCase):
    """Runs the pictures of ui/shell.js: stored dates, times and numbers are shown by form602format and typed text goes back."""
    SCRIPT = """
    const element = (kind, format) => ({dataset: {format}, classList: {contains: name => name === kind}});
    %s
    const date = element('date-pick', 'd.M.yyyy'), time = element('timeInput', 'H:mm'), money = element('numberInput', '# ##0,00');
    const output = (format) => element('outputelement', format);
    console.log(JSON.stringify({
      shown: [shownValue(date, '1990-02-01'), shownValue(date, 'neco'), shownValue(time, '08:05:00'), shownValue(money, '1234567.5'),
              shownValue(money, '0.125'), shownValue(output('# ##0,00'), '0.125'), shownValue(output('##0,00 Kč'), '12'),
              shownValue(output('d. M. yyyy'), '2026-11-10'), shownValue(output('H:mm:ss'), '7:05'), shownValue(output('attch-size-kB'), '1536'),
              shownValue(element('numberInput', ''), '1.5'), shownValue(element('numberInput', "#0,00 '%%'"), '12'),
              shownValue(money, '00.0'), shownValue(output('# ##0,00'), '00.0')],
      rounded: ['2.675', '1.005', '9.999', '-0.001', '-1234.565', '.5'].map(value => shownValue(output('# ##0,00'), value)),
      stored: [storedValue(date, '1. 2. 1990'), storedValue(date, '01.02.1990'), storedValue(date, '1990-2-1'), storedValue(date, '31.2.1990'),
               storedValue(time, '8.30'), storedValue(time, '8:30:15'), storedValue(time, '24:00'), storedValue(money, '1 234 567,50'),
               storedValue(money, '-12'), storedValue(money, '12 Kč'), storedValue(element('numberInput', '##0,00 Kč'), '12,5 Kč'),
               storedValue(element('numberInput', "#0,00 '%%'"), '12,5 %%')],
      picker: ['d.M.yyyy', 'dd.MM.yy', 'd. MMMM yyyy', ''].map(pickerFormat),
    }));
    """

    def run_page(self):
        source = ui_source("shell.js")
        code = re.search(r"  const pad = .*?(?=\n  const setValue = )", source, re.S).group(0)
        picker = re.search(r"  const pickerFormat = .*?;\n", source, re.S).group(0)
        return json.loads(run_in_node(self.SCRIPT % (code + "\n" + picker)))

    def test_stored_values_are_shown_by_the_picture(self):
        self.assertEqual(self.run_page()["shown"], [
            "1.2.1990", "neco", "8:05", "1\u00a0234\u00a0567,50", "0,125", "0,13", "12,00 Kč", "10. 11. 2026", "7:05:00", "1,5\u00a0kB", "1.5", "12,00 %", "", "0,00"])

    def test_an_output_rounds_the_decimal_digits_as_written(self):
        self.assertEqual(self.run_page()["rounded"], ["2,68", "1,01", "10,00", "0,00", "-1\u00a0234,57", "0,50"])

    def test_typed_text_goes_back_to_the_stored_form(self):
        self.assertEqual(self.run_page()["stored"], [
            "1990-02-01", "1990-02-01", "1990-02-01", "31.2.1990", "08:30:00", "08:30:15", "24:00", "1234567.50", "-12", "12 Kč", "12.5", "12.5"])

    def test_the_date_picker_writes_by_the_same_picture(self):
        self.assertEqual(self.run_page()["picker"], ["d.m.yy", "dd.mm.y", "yy-mm-dd", "yy-mm-dd"])


@needs_node
class CheckBoxGroupsOnThePage(unittest.TestCase):
    """Runs the check boxes of ui/shell.html: boxes of one bind with their own values make one choice in each copy."""
    SCRIPT = """
    const window = globalThis;
    const SECTION_COPY = '.copy', sent = [];
    const box = (name, value, copy, off) => ({type: 'checkbox', name, value, id: name, checked: false, dataset: off === undefined ? {} : {off},
                                             closest: () => copy});
    const boxes = [box('podava', '1', null), box('podava', '2', null), box('podava', '3', null), box('podava', '1', 'kopie'),
                   box('souhlas', 'ano', null, 'ne')];
    const elementsNamed = name => boxes.filter(element => element.name === name);
    const $ = element => [element];
    const gtk_handler_start = () => {}, get_parent_repe = () => '';
    const fieldKind = () => '', storedValue = (field, text) => text, shownValue = (field, value) => value;
    window.field_changed_handler = () => sent.push('other field');
    const send = message => sent.push(JSON.parse(message).data.value);
    %s
    eval(process.argv[1]);
    console.log(JSON.stringify({checked: boxes.map(element => element.checked), sent}));
    """

    def page_after(self, call):
        source = ui_source("shell.js")
        code = re.search(r"  const checkboxGroupOf = .*?\n  \};", source, re.S).group(0)
        return json.loads(run_in_node(self.SCRIPT % code, call))

    def test_the_value_of_the_field_checks_its_box_in_that_copy_only(self):
        self.assertEqual(self.page_after("set_checkbox_value(boxes[1], '2')")["checked"], [False, True, False, False, False])
        self.assertEqual(self.page_after("set_checkbox_value(boxes[0], 'off')")["checked"], [False] * 5)

    def test_checking_a_box_writes_its_value_and_unchecks_the_others(self):
        after = self.page_after("boxes[0].checked = true; boxes[1].checked = true; field_changed_handler(boxes[1])")
        self.assertEqual(after, {"checked": [False, True, False, False, False], "sent": ["2"]})

    def test_unchecking_a_box_writes_its_off_value_or_nothing(self):
        self.assertEqual(self.page_after("field_changed_handler(boxes[1])")["sent"], [""])
        self.assertEqual(self.page_after("field_changed_handler(boxes[4])")["sent"], ["ne"])

    def test_other_fields_change_as_before(self):
        self.assertEqual(self.page_after("field_changed_handler({type: 'text'})")["sent"], ["other field"])


@needs_node
class RegisterLookupOnThePage(unittest.TestCase):
    """Runs the lookup handling of ui/shell.js: the user confirms, the server asks the register, the script runs again."""
    SCRIPT = """
    const SESSION = 's1', sent = [], statuses = [], alerts = [], asked = [];
    const setStatus = text => statuses.push(text), alert = text => alerts.push(text), send = message => sent.push(JSON.parse(message));
    const [confirmed, server] = JSON.parse(process.argv[1]);
    const confirm = () => confirmed;
    const fetch = async (address, request) => { asked.push([address, JSON.parse(request.body)]);
      if (server === 'down') throw new Error('offline'); return {ok: server !== 'refused', json: async () => server}; };
    %s
    askRegister({url: 'https://ares.gov.cz/x/00006947', question: 'Poslat?', retry: {field: 'ico', repe: '', answers: [], lookups: {}}})
      .then(() => console.log(JSON.stringify({sent, statuses, alerts, asked})));
    """

    def run_page(self, confirmed, server):
        page = ui_source("shell.js")
        part = re.search(r"  const registerUnreachable = .*?\n  const askRegister = .*?\n  \};", page, re.S).group(0)
        return json.loads(run_in_node(self.SCRIPT % part, json.dumps([confirmed, server])))

    def test_confirmed_lookup_runs_the_script_again_with_the_answer(self):
        page = self.run_page(True, {"status": 200, "body": "{}"})
        self.assertEqual(page["asked"], [["/lookup?s=s1", {"url": "https://ares.gov.cz/x/00006947"}]])
        self.assertEqual(page["sent"], [{"type": "run_form_script", "data": {"field": "ico", "repe": "", "answers": [],
                                         "lookups": {"https://ares.gov.cz/x/00006947": {"status": 200, "body": "{}"}}}}])

    def test_declined_lookup_asks_nothing(self):
        page = self.run_page(False, None)
        self.assertEqual((page["asked"], page["sent"]), ([], []))
        self.assertIn("nepotvrdili", page["statuses"][-1])

    def test_unreachable_register_says_so_and_runs_nothing(self):
        for server in ("down", "refused", {"error": "Registr ARES teď není dostupný."}):
            with self.subTest(server=server):
                page = self.run_page(True, server)
                self.assertEqual(page["sent"], [])
                self.assertEqual(len(page["alerts"]), 1)


@needs_node
class ValueOutsideACodeList(unittest.TestCase):
    """Runs keepingValueOutsideTheList of ui/shell.js: a field that became a list keeps a text typed in before."""
    SCRIPT = """
    class Option { constructor(text, value) { this.text = text; this.value = value; } }
    const select = value => ({tagName: 'SELECT', options: [new Option('', ''), new Option('Česká republika', 'CZ')],
                              append(option) { this.options.push(option); }});
    %s
    console.log(JSON.stringify(JSON.parse(process.argv[1]).map(value => keepingValueOutsideTheList(select(), value).options.map(option => option.value))));
    """

    def test_only_a_value_the_list_lacks_is_added(self):
        part = re.search(r"  const keepingValueOutsideTheList = .*?\n  \};", ui_source("shell.js"), re.S).group(0)
        lists = json.loads(run_in_node(self.SCRIPT % part, json.dumps(["CZ", "Česká republika", "", "cz"])))
        self.assertEqual(lists, [["", "CZ"], ["", "CZ"], ["", "CZ"], ["", "CZ", "cz"]])


@needs_node
class RadioButtonsInSectionCopies(unittest.TestCase):
    """Runs the radio button handling of ui/shell.html on a page with a group outside sections and two copies of a section."""
    SCRIPT = """
    const window = globalThis, sent = [];
    const formsById = new Map();
    const document = {body: {append() {}}, createElement: tag => tag === 'div'
      ? {children: [], append(form) { this.children.push(form); formsById.set(form.id, form); }, get childElementCount() { return this.children.length; }}
      : {id: ''}};
    const copies = [{name: 'sekce-rep-0'}, {name: 'sekce-rep-1'}];
    const radio = (name, value, copy) => ({type: 'radio', name, value, checked: false, copy, id: `${name}-${value}`, attributes: {},
      closest: () => copy, getAttribute(key) { return this.attributes[key] ?? null; }, setAttribute(key, text) { this.attributes[key] = text; },
      get form() { return formsById.get(this.attributes.form) ?? null; }});
    const radios = [radio('mimo', 'x', null), radio('mimo', 'y', null), ...copies.flatMap(copy => ['a', 'b'].map(value => radio('r', value, copy)))];
    const page = {querySelectorAll: () => radios};
    const elementsNamed = name => radios.filter(candidate => candidate.name === name);
    const $ = element => element?.wrapped ? element : {wrapped: element, hasClass: () => false};
    const is_array = Array.isArray;
    const get_html_elem = (parent, name) => copies.find(copy => copy.name === name)
      ?? radios.find(candidate => candidate.name === name && candidate.copy === (parent?.wrapped ?? null));
    const set_input_value = () => { throw new Error('a radio button reached set_input_value'); };
    const gtk_handler_start = () => {}, send = message => sent.push(JSON.parse(message)), setStatus = () => {};
    const shortOneLine = text => text, labelFor = () => '', get_parent_repe = field => field.copy ? `block---${field.copy.name}` : '';
    let lastField = null;
    %s
    eval(process.argv[1]);
    console.log(JSON.stringify({checked: radios.filter(candidate => candidate.checked).map(candidate => (candidate.copy?.name ?? 'mimo') + ':' + candidate.value),
                                forms: radios.map(candidate => candidate.getAttribute('form')), sent}));
    """

    def page_after(self, call):
        page = ui_source("shell.js")
        parts = [re.search(pattern, page, re.S).group(0) for pattern in (
            r"  const SECTION_COPY = .*?window\.fill_inputs = .*?\n  \};", r"  function applyDefault\(.*?\n  \}")]
        script = self.SCRIPT % "\n".join(parts)
        return json.loads(run_in_node(script, call))

    def test_each_copy_shows_its_own_value(self):
        page = self.page_after("fill_inputs(null, {mimo: 'y', sekce: [{r: 'b'}, {r: 'a'}]})")
        self.assertEqual(page["checked"], ["mimo:y", "sekce-rep-0:b", "sekce-rep-1:a"])

    def test_empty_value_leaves_no_button_of_the_copy_chosen(self):
        page = self.page_after("fill_inputs(null, {sekce: [{r: 'a'}, {r: 'a'}]}); fill_inputs(null, {sekce: [{r: 'a'}, {r: ''}]})")
        self.assertEqual(page["checked"], ["sekce-rep-0:a"])

    def test_each_copy_is_a_group_of_its_own(self):
        forms = self.page_after("fill_inputs(null, {})")["forms"]
        self.assertEqual(forms[:2], [None, None])
        self.assertEqual(forms[2], forms[3])
        self.assertEqual(forms[4], forms[5])
        self.assertNotEqual(forms[2], forms[4])

    def test_copy_cloned_with_the_group_of_its_original_gets_its_own(self):
        clone = ("fill_inputs(null, {}); copies[1] = {name: 'sekce-rep-1'}; radios.slice(4).forEach(button => { button.copy = copies[1]; button.setAttribute('form', radios[2].getAttribute('form')); }); "
                 "fill_inputs(null, {})")
        forms = self.page_after(clone)["forms"]
        self.assertNotEqual(forms[2], forms[4])

    def test_value_by_name_alone_goes_to_the_first_group_and_clears_its_choice(self):
        page = self.page_after("fill_inputs(null, {mimo: 'x', sekce: [{r: 'a'}, {r: 'a'}]}); set_radio_value('r', 'b'); set_radio_value('mimo', '')")
        self.assertEqual(page["checked"], ["sekce-rep-0:b", "sekce-rep-1:a"])

    def test_default_value_is_stored_for_the_copy_of_the_field(self):
        page = self.page_after("fill_inputs(null, {sekce: [{r: 'b'}, {r: 'b'}]}); lastField = radios[5]; applyDefault({field: 'r', value: 'a'})")
        self.assertEqual(page["checked"], ["sekce-rep-0:b", "sekce-rep-1:a"])
        self.assertEqual(page["sent"], [{"type": "store_val", "data": {"field": "r", "value": "a", "repe": "block---sekce-rep-1", "input_id": "r-b"}}])


@needs_node
class SavedFileNames(unittest.TestCase):
    """Runs plainName from ui/files.js: a name the hosts refuse would drop the whole save request silently."""

    def test_every_name_becomes_one_the_hosts_accept(self):
        names = ["smlouva: v2.pdf", "složka/příloha.pdf", "a:b.pdf", "C:\\dokumenty\\x.pdf", "slozka/", ".", "..", "a/..",
                 "", "x\x00y.txt", "tab\tname.txt", "obyčejný název.pdf"]
        script = "console.log(JSON.stringify(JSON.parse(process.argv[1]).map(window.zfoFiles.plainName)));"
        out = run_ui_scripts(["bridge.js", "files.js"], script, json.dumps(names))
        plain = json.loads(out)
        self.assertTrue(all(desktop.is_plain_file_name(name) for name in plain), plain)
        self.assertEqual(plain[:6], ["smlouva_ v2.pdf", "příloha.pdf", "a_b.pdf", "x.pdf", "soubor", "soubor"])
        self.assertEqual(plain[-1], "obyčejný název.pdf")


@needs_node
class RevocationVerdict(unittest.TestCase):
    """Runs the decision in ui/bridge.js: the certificate below was revoked on 1 June."""
    BEFORE, AFTER = "2026-01-01T00:00:00+00:00", "2026-09-01T00:00:00+00:00"
    SCRIPT = """
    window.fetch = async () => ({ok: true, json: async () => ({c: {status: 'revoked', revoked_at: '2026-06-01T00:00:00+00:00'}})});
    const sigs = JSON.parse(process.argv[1]), r = window.zfoRevocation;
    r.ask('s', sigs, () => {});
    setTimeout(() => console.log(JSON.stringify(sigs.map(sig => [r.provenBeforeRevocation(sig), r.revoked(sig), r.revokedBeforeSigning(sig)]))), 50);
    """

    def verdict(self, kind, proof_at, signed_at):
        sig = {"certificate": "c", "signed_at": signed_at, "proof": {"kind": kind, "at": proof_at} if kind else None}
        out = run_ui_scripts(["bridge.js"], self.SCRIPT, json.dumps([sig]))
        return tuple(json.loads(out)[0])

    def test_stamp_before_revocation_keeps_the_signature_valid(self):
        for kind in ("signature", "document"):
            self.assertEqual(self.verdict(kind, self.BEFORE, self.AFTER), (True, False, False))

    def test_signature_stamp_after_revocation_is_invalid(self):
        self.assertEqual(self.verdict("signature", self.AFTER, self.BEFORE), (False, True, True))

    def test_later_document_stamp_leaves_the_signers_claim(self):
        self.assertEqual(self.verdict("document", self.AFTER, self.BEFORE), (False, True, False))
        self.assertEqual(self.verdict("document", self.AFTER, self.AFTER), (False, True, True))

    def test_without_a_stamp_the_signers_claim_decides(self):
        self.assertEqual(self.verdict(None, None, self.BEFORE), (False, True, False))
        self.assertEqual(self.verdict(None, None, self.AFTER), (False, True, True))


@needs_node
class StatusKeptInAFileOnThePage(unittest.TestCase):
    """Runs ui/bridge.js for a signature stamped on 1 January whose file says the certificate was good then."""
    KEPT = {"status": "good", "from_file": {"kind": "crl", "issued_at": "2026-01-01T00:00:00+00:00", "before_signing": False}}
    SCRIPT = """
    const [sig, asked] = JSON.parse(process.argv[1]), r = window.zfoRevocation;
    window.fetch = async () => ({ok: true, json: async () => ({c: asked})});
    const before = r.line(sig);
    r.ask('s', [sig], () => {});
    setTimeout(() => console.log(JSON.stringify([before, r.line(sig), r.revoked(sig), r.state(sig)])), 50);
    """

    def shown(self, asked, kept=None, proof_at="2026-01-01T00:00:00+00:00"):
        sig = {"certificate": "c", "signed_at": proof_at, "proof": {"kind": "signature", "at": proof_at},
               "status_in_file": kept or self.KEPT}
        return json.loads(run_ui_scripts(["bridge.js"], self.SCRIPT, json.dumps([sig, asked])))

    def test_status_from_the_file_shows_before_the_issuer_is_asked(self):
        self.assertIn("V\u00a0době podpisu nebyl certifikát zrušený. Stav je uložený v\u00a0souboru: seznam zrušených certifikátů", self.shown({})[0])

    def test_status_from_the_file_stands_in_when_the_issuer_says_nothing(self):
        before, line, revoked, _ = self.shown({"status": "unknown", "reason": "Certifikát už vypršel."})
        self.assertEqual(line, before)
        self.assertFalse(revoked)

    def test_what_the_issuer_says_today_comes_first(self):
        self.assertIn("Certifikát není zrušený.", self.shown({"status": "good"})[1])
        _, line, revoked, state = self.shown({"status": "revoked", "revoked_at": "2025-06-01T00:00:00+00:00"})
        self.assertTrue(revoked)
        self.assertNotIn("uložený", line + state)

    def test_revocation_kept_in_the_file_makes_the_signature_invalid(self):
        kept = {"status": "revoked", "revoked_at": "2025-12-01T00:00:00+00:00", "from_file": {"kind": "ocsp", "issued_at": "2026-01-01T00:00:00+00:00"}}
        _, line, revoked, state = self.shown({"status": "unknown", "reason": ""}, kept)
        self.assertTrue(revoked)
        self.assertIn("před časem z časového razítka", state)
        self.assertIn("Stav je uložený v\u00a0souboru: odpověď vydavatele z\u00a0", line)

    def test_status_issued_before_the_signing_is_said_in_weaker_words_with_its_time(self):
        for kind, words, in_force in (("crl", "Podle seznamu zrušených certifikátů", "který v době podpisu platil"),
                                      ("ocsp", "Podle odpovědi vydavatele", "která v době podpisu platila")):
            kept = {"status": "good", "from_file": {"kind": kind, "issued_at": "2026-01-01T12:00:00+00:00", "before_signing": True}}
            line = self.shown({"status": "unknown", "reason": ""}, kept)[1]
            self.assertRegex(line, words + r" z 1\. 1\. 2026\s\d{1,2}:\d{2}, " + in_force + ", certifikát zrušený nebyl\\. "
                             "Stav je uložený v souboru a vznikl před podpisem\\.")
            self.assertNotIn("V době podpisu nebyl", line)

    def test_unusable_status_in_the_file_is_said(self):
        kept = {"status": "unknown", "reason": "Stav certifikátu uložený v souboru v době podpisu už neplatil."}
        before, line, _, _ = self.shown({"status": "unknown", "reason": "Certifikát už vypršel."}, kept)
        self.assertEqual(before, "")
        self.assertIn("Certifikát už vypršel. Stav certifikátu uložený v souboru v době podpisu už neplatil.", line)


@needs_node
class ButtonFramesOnThePage(unittest.TestCase):
    """Runs the test of ui/shell.html that tells whether the form itself draws a frame around its button."""

    SCRIPT = """
    %s
    const sides = (styles, widths) => Object.fromEntries(['Top', 'Right', 'Bottom', 'Left'].flatMap((side, index) =>
      [[`border${side}Style`, styles[index]], [`border${side}Width`, widths[index]]]));
    const all = (style, width) => sides(Array(4).fill(style), Array(4).fill(width));
    console.log(JSON.stringify([
      drawsWholeFrame(all('solid', '1px')), drawsWholeFrame(all('none', '0px')), drawsWholeFrame(all('solid', '0px')),
      drawsWholeFrame(sides(['none', 'none', 'solid', 'none'], ['0px', '0px', '1px', '0px'])),
    ]));
    """

    def frames(self):
        code = re.search(r"  const drawsWholeFrame = .*?;\n", ui_source("shell.js"), re.S).group(0)
        return json.loads(run_in_node(self.SCRIPT % code))

    def test_a_border_on_all_four_sides_is_a_frame(self):
        self.assertEqual(self.frames()[0], True)

    def test_no_border_a_border_without_width_or_a_single_line_is_no_frame(self):
        self.assertEqual(self.frames()[1:], [False, False, False])


@needs_node
class SigningDialogCertificates(unittest.TestCase):
    """Runs zfoCertificates of ui/bridge.js on a small stand-in for the document and for the local server."""
    SCRIPT = """
    const makeElement = () => {
      const element = {style: {}, children: [], listeners: {}, hidden: false, textContent: '', value: '', disabled: false, title: '',
        append(...items) { this.children.push(...items); },
        addEventListener(type, listener) { (this.listeners[type] ||= []).push(listener); },
        fire(type) { for (const listener of this.listeners[type] || []) listener({}); }};
      return element;
    };
    const SYSTEM = {id: 'system:' + 'b'.repeat(40), subject: 'Karel', source: 'system', token: false, needs_password: false,
                    not_after: '01. 01. 2030', key_type: 'rsa'};
    const token = (id, extra = {}) => ({id: 'pkcs11:' + id.repeat(40), subject: 'Jan ' + id, source: 'pkcs11', token: true,
                                        software: false, needs_password: true, not_after: '01. 01. 2030', key_type: 'rsa', ...extra});
    const answer = (body, status = 200) => ({ok: status === 200, status, json: async () => body,
                                            text: async () => (typeof body === 'string' ? body : JSON.stringify(body))});
    const requests = [];
    const requestedUrls = [];
    const serve = routes => {
      window.fetch = async url => { requestedUrls.push(url); const path = url.split('?')[0]; requests.push(path); return routes[path](); };
    };
    const flush = async () => { for (let i = 0; i < 5; i++) await new Promise(resolve => setTimeout(resolve, 0)); };
    const build = (...args) => {
      const root = makeElement();
      const parts = {select: makeElement(), '[data-cert-password]': makeElement(), '[data-cert-password-label]': makeElement(),
                     input: makeElement(), '[data-cert-add]': makeElement(), '[data-cert-status]': makeElement(),
                     '[data-cert-retry]': makeElement()};
      parts['[data-cert-password]'].querySelector = selector => parts[selector];
      root.querySelector = selector => parts[selector];
      Object.defineProperty(root, 'innerHTML', {set() {}});
      Object.defineProperty(parts.select, 'innerHTML', {set(html) {
        this.children = [{value: '', textContent: html.replace(/<[^>]*>/g, ''), isPlaceholder: true}]; this.value = ''; }});
      document.createElement = tag => (tag === 'div' ? root : makeElement());
      const certificates = window.zfoCertificates('session', ...args);
      return {certificates, parts, root};
    };
    const opened = (...args) => { const built = build(...args); built.certificates.refresh(); return built; };
    const optionsOf = parts => parts.select.children.filter(option => !option.isPlaceholder);
    const describe = option => ({text: option.textContent, disabled: option.disabled, title: option.title});
    const choose = (parts, id) => { parts.select.value = id; parts.select.fire('change'); };
    %s
    """

    def run_dialog(self, body):
        return json.loads(run_ui_scripts(["bridge.js"], self.SCRIPT % ("(async () => {" + body + "})();")))

    def test_token_certificates_are_appended_after_the_dialog_opens(self):
        seen = self.run_dialog("""
            let release;
            serve({'/identities': async () => answer([SYSTEM]), '/token-identities': () => new Promise(resolve => { release = resolve; })});
            const {parts} = opened();
            await flush();
            const waiting = {status: parts['[data-cert-status]'].textContent, hidden: parts['[data-cert-status]'].hidden,
                             options: optionsOf(parts).map(option => option.textContent)};
            release(answer([token('a')]));
            await flush();
            console.log(JSON.stringify({waiting, options: optionsOf(parts).map(option => option.textContent),
                                        done: parts['[data-cert-status]'].hidden}));
        """)
        self.assertEqual(seen["waiting"]["status"], "Hledám certifikáty na kartách…")
        self.assertFalse(seen["waiting"]["hidden"])
        self.assertEqual(len(seen["waiting"]["options"]), 1)
        self.assertEqual(len(seen["options"]), 2)
        self.assertTrue(seen["options"][1].startswith("🔑 Jan a"))
        self.assertTrue(seen["done"])

    def test_cards_are_not_read_before_the_dialog_opens(self):
        seen = self.run_dialog("""
            serve({'/identities': async () => answer([SYSTEM]), '/token-identities': async () => answer([token('a')])});
            const {certificates} = build();
            await flush();
            const before = requests.filter(url => url === '/token-identities').length;
            certificates.refresh();
            await flush();
            console.log(JSON.stringify({before, urls: requestedUrls.filter(url => url.startsWith('/token-identities'))}));
        """)
        self.assertEqual(seen, {"before": 0, "urls": ["/token-identities?s=session"]})

    def test_failed_token_listing_offers_retry(self):
        seen = self.run_dialog("""
            let failing = true;
            serve({'/identities': async () => answer([]),
                   '/token-identities': async () => (failing ? answer('Karta neodpověděla. Zkuste ji vytáhnout a znovu vložit.', 400)
                                                             : answer([token('a')]))});
            const {parts} = opened();
            await flush();
            const failed = {status: parts['[data-cert-status]'].textContent, retryHidden: parts['[data-cert-retry]'].hidden};
            failing = false;
            parts['[data-cert-retry]'].fire('click');
            await flush();
            console.log(JSON.stringify({failed, requests: requests.filter(url => url === '/token-identities').length,
                                        options: optionsOf(parts).length, retryHidden: parts['[data-cert-retry]'].hidden}));
        """)
        self.assertEqual(seen["failed"]["status"], "Karta neodpověděla. Zkuste ji vytáhnout a znovu vložit.")
        self.assertFalse(seen["failed"]["retryHidden"])
        self.assertEqual(seen["requests"], 2)
        self.assertEqual(seen["options"], 1)
        self.assertTrue(seen["retryHidden"])

    def test_unexplained_failure_of_the_token_listing_uses_the_general_text(self):
        seen = self.run_dialog("""
            serve({'/identities': async () => answer([]), '/token-identities': async () => { throw new Error('offline'); }});
            const {parts} = opened();
            await flush();
            console.log(JSON.stringify(parts['[data-cert-status]'].textContent));
        """)
        self.assertEqual(seen, "Certifikáty z karet se nepodařilo načíst.")

    def test_ec_certificates_are_disabled_for_zfo(self):
        seen = self.run_dialog("""
            serve({'/identities': async () => answer([]), '/token-identities': async () => answer([token('a'), token('c', {key_type: 'ec'})])});
            const zfo = opened({rsaOnly: true});
            await flush();
            const pdf = opened();
            await flush();
            console.log(JSON.stringify({zfo: optionsOf(zfo.parts).map(describe), pdf: optionsOf(pdf.parts).map(describe)}));
        """)
        self.assertEqual(seen["zfo"][0]["disabled"], False)
        self.assertEqual(seen["zfo"][1]["disabled"], True)
        self.assertEqual(seen["zfo"][1]["title"], "Podpis ZFO vyžaduje klíč RSA.")
        self.assertTrue(seen["zfo"][1]["text"].endswith(" – jen pro PDF"))
        self.assertNotIn("jen pro PDF", seen["zfo"][0]["text"])
        self.assertEqual([option["disabled"] for option in seen["pdf"]], [False, False])

    def test_unusable_certificates_are_disabled_with_their_reason(self):
        seen = self.run_dialog("""
            serve({'/identities': async () => answer([{...SYSTEM, key_type: 'ec', unusable: 'Tento certifikát nejde použít.'}]),
                   '/token-identities': async () => answer([])});
            const {parts} = opened();
            await flush();
            console.log(JSON.stringify(optionsOf(parts).map(describe)));
        """)
        self.assertEqual(seen[0]["disabled"], True)
        self.assertEqual(seen[0]["title"], "Tento certifikát nejde použít.")
        self.assertTrue(seen[0]["text"].endswith(" – zatím nejde použít"))

    def test_replaced_system_entry_disappears(self):
        seen = self.run_dialog("""
            serve({'/identities': async () => answer([SYSTEM, {...SYSTEM, id: 'system:' + 'd'.repeat(40), subject: 'Dana'}]),
                   '/token-identities': async () => answer([token('e', {replaces: SYSTEM.id})])});
            const {parts} = opened();
            await flush();
            console.log(JSON.stringify(optionsOf(parts).map(option => option.value)));
        """)
        self.assertEqual(seen, ["system:" + "d" * 40, "pkcs11:" + "e" * 40])

    def test_selected_system_entry_moves_to_its_replacement(self):
        seen = self.run_dialog("""
            let release;
            serve({'/identities': async () => answer([SYSTEM]), '/token-identities': () => new Promise(resolve => { release = resolve; })});
            const {parts} = opened();
            await flush();
            choose(parts, SYSTEM.id);
            release(answer([token('e', {replaces: SYSTEM.id})]));
            await flush();
            console.log(JSON.stringify(parts.select.value));
        """)
        self.assertEqual(seen, "pkcs11:" + "e" * 40)

    def test_pin_label_for_hardware_tokens(self):
        seen = self.run_dialog("""
            serve({'/identities': async () => answer([SYSTEM, {...SYSTEM, id: 'file:' + 'f'.repeat(40), source: 'file', needs_password: true}]),
                   '/token-identities': async () => answer([token('a'), token('s', {token: false, software: true}),
                                                            token('p', {needs_password: false})])});
            const {certificates, parts} = opened();
            await flush();
            const labelOf = id => {
              choose(parts, id);
              return {label: parts['[data-cert-password-label]'].textContent, hidden: parts['[data-cert-password]'].hidden,
                      message: certificates.missingPasswordMessage()};
            };
            console.log(JSON.stringify({hardware: labelOf('pkcs11:' + 'a'.repeat(40)), software: labelOf('pkcs11:' + 's'.repeat(40)),
                                        file: labelOf('file:' + 'f'.repeat(40)), pad: labelOf('pkcs11:' + 'p'.repeat(40))}));
        """)
        self.assertEqual(seen["hardware"], {"label": "PIN", "hidden": False, "message": "Zadej PIN."})
        self.assertEqual(seen["software"], {"label": "Heslo", "hidden": False, "message": "Zadej heslo."})
        self.assertEqual(seen["file"]["label"], "Heslo k souboru s certifikátem")
        self.assertIsNone(seen["file"]["message"])
        self.assertTrue(seen["pad"]["hidden"])
        self.assertIsNone(seen["pad"]["message"])

    def test_switching_certificates_clears_the_typed_pin(self):
        seen = self.run_dialog("""
            serve({'/identities': async () => answer([]), '/token-identities': async () => answer([token('a'), token('b')])});
            const {certificates, parts} = opened();
            await flush();
            choose(parts, 'pkcs11:' + 'a'.repeat(40));
            parts.input.value = '1234';
            choose(parts, 'pkcs11:' + 'b'.repeat(40));
            console.log(JSON.stringify(parts.input.value));
        """)
        self.assertEqual(seen, "")

    def test_clearing_the_password_empties_the_field(self):
        seen = self.run_dialog("""
            serve({'/identities': async () => answer([]), '/token-identities': async () => answer([token('a')])});
            const {certificates, parts} = opened();
            await flush();
            choose(parts, 'pkcs11:' + 'a'.repeat(40));
            parts.input.value = '1234';
            certificates.clearPassword();
            console.log(JSON.stringify(parts.input.value));
        """)
        self.assertEqual(seen, "")

    def test_reopening_the_dialog_lists_the_cards_again(self):
        seen = self.run_dialog("""
            let inserted = [];
            serve({'/identities': async () => answer([]), '/token-identities': async () => answer(inserted)});
            const {certificates, parts} = opened();
            await flush();
            const before = optionsOf(parts).length;
            inserted = [token('a')];
            certificates.refresh();
            await flush();
            console.log(JSON.stringify({before, after: optionsOf(parts).length,
                                        requests: requests.filter(url => url === '/token-identities').length}));
        """)
        self.assertEqual(seen, {"before": 0, "after": 1, "requests": 2})

    def test_refresh_does_not_run_two_listings_at_once(self):
        seen = self.run_dialog("""
            let release;
            serve({'/identities': async () => answer([]), '/token-identities': () => new Promise(resolve => { release = resolve; })});
            const {certificates} = opened();
            await flush();
            certificates.refresh();
            certificates.refresh();
            release(answer([]));
            await flush();
            console.log(JSON.stringify(requests.filter(url => url === '/token-identities').length));
        """)
        self.assertEqual(seen, 1)

    def test_failed_refresh_removes_the_cards_listed_before(self):
        seen = self.run_dialog("""
            let failing = false;
            serve({'/identities': async () => answer([]),
                   '/token-identities': async () => (failing ? answer('Karta neodpověděla.', 400) : answer([token('a')]))});
            const {certificates, parts} = opened();
            await flush();
            const before = optionsOf(parts).length;
            failing = true;
            certificates.refresh();
            await flush();
            console.log(JSON.stringify({before, after: optionsOf(parts).length, status: parts['[data-cert-status]'].textContent}));
        """)
        self.assertEqual(seen, {"before": 1, "after": 0, "status": "Karta neodpověděla."})

    def test_a_typed_pin_is_no_longer_missing(self):
        seen = self.run_dialog("""
            serve({'/identities': async () => answer([]), '/token-identities': async () => answer([token('a')])});
            const {certificates, parts} = opened();
            await flush();
            choose(parts, 'pkcs11:' + 'a'.repeat(40));
            parts.input.value = '1234';
            console.log(JSON.stringify({message: certificates.missingPasswordMessage(), password: certificates.password()}));
        """)
        self.assertEqual(seen, {"message": None, "password": "1234"})


@needs_node
class PreparingASubmission(unittest.TestCase):
    """Runs the dialog texts of ui/shell.js: what gets saved and where to send it, only from what the form names."""
    SCRIPT = """
    const native = process.argv[1] === 'host' ? {} : null;
    %s
    console.log(JSON.stringify(submissionDialogText(...JSON.parse(process.argv[2]))));
    """
    INFO = {"zfo": "zadost.zfo", "pdf": "zadost.pdf", "signedZfo": "zadost-podepsany.zfo", "signedPdf": "zadost-podepsany.pdf",
            "signAgainZfo": "zadost-podepsany-2.zfo", "databox": None, "subject": None}

    def text(self, info, options=None, host="host"):
        function = re.search(r"const submissionDialogText = .*?\n  \}\);", ui_source("shell.js"), re.S).group(0)
        return json.loads(run_in_node(self.SCRIPT % function, host, json.dumps([info, options or {}])))

    def test_a_form_naming_its_office_shows_the_data_box_and_the_subject(self):
        text = self.text({**self.INFO, "databox": "5ffu6xk", "subject": "Oznámení o nástupu do zaměstnání"})
        self.assertEqual(text["recipient"], [{"label": "Datová schránka úřadu", "value": "5ffu6xk"},
                                             {"label": "Předmět", "value": "Oznámení o nástupu do zaměstnání"}])
        self.assertEqual(text["how"], "Pošlete ho z\u00a0Datovky nebo z\u00a0webu datové schránky.")

    def test_a_form_naming_nobody_gets_the_general_way(self):
        text = self.text(self.INFO)
        self.assertEqual(text["recipient"], [])
        self.assertEqual(text["how"], "Pošlete podání úřadu, kterému je formulář určen: datovou schránkou z\u00a0Datovky "
                                      "nebo z\u00a0webu datové schránky, nebo ho nahrajte na portál úřadu.")

    def test_the_pdf_is_ticked_only_when_the_form_attaches_it(self):
        attached = self.text(self.INFO, {"pdfFromForm": True})["files"]
        offered = self.text(self.INFO)["files"]
        self.assertEqual([(file["name"], file["checked"]) for file in attached], [("zadost.zfo", True), ("zadost.pdf", True)])
        self.assertEqual(attached[1]["note"], "formulář ho k\u00a0podání přikládá")
        self.assertEqual((offered[1]["checked"], offered[1]["note"]), (False, "PDF formuláře"))

    def test_problems_and_a_signature_older_than_the_changes_are_said(self):
        text = self.text(self.INFO, {"problems": 2, "signedChanged": True})
        self.assertEqual(text["warnings"], [
            "Formulář má nevyplněná povinná pole nebo chyby, jsou vyznačené ve formuláři. Uložit ho můžete i\u00a0tak.",
            "Formulář jste po podpisu změnili. Podepište ho znovu tlačítkem „Podepsat a\u00a0uložit“, jinak se uloží bez podpisu. "
            "Podepsaný formulář dostane jméno „zadost-podepsany-2.zfo“."])
        self.assertTrue(text["signAgain"])
        self.assertEqual(self.text(self.INFO)["warnings"], [])

    def test_a_form_signed_since_its_last_change_shows_the_signed_names(self):
        files = self.text(self.INFO, {"signedUnchanged": True})["files"]
        self.assertEqual([file["name"] for file in files], ["zadost-podepsany.zfo", "zadost-podepsany.pdf"])
        self.assertEqual([file["name"] for file in self.text(self.INFO)["files"]], ["zadost.zfo", "zadost.pdf"])

    def test_the_dialog_is_told_whether_the_form_is_signed_since_its_last_change(self):
        self.assertIn("submissionDialogText(info, {pdfFromForm: pdf, problems, signedChanged: submission.signedChanged, "
                      "signedUnchanged: submission.signedUnchanged})", ui_source("shell.js"))

    def test_without_a_host_the_form_is_saved_where_it_is(self):
        self.assertEqual(self.text(self.INFO)["save"], "Vybrat složku a uložit")
        self.assertEqual(self.text(self.INFO, host="none")["save"], "Uložit formulář")

    def test_a_cancelled_folder_saves_nothing(self):
        handler = re.search(r"window\.zfoSubmissionFolderChosen = .*?\n  \};", ui_source("shell.js"), re.S).group(0)
        script = ("const window = globalThis, posted = []; let status = '';"
                  "const setStatus = text => { status = text; }; const fetch = () => posted.push('fetch');"
                  "%s\nzfoSubmissionFolderChosen(null).then(() => console.log(JSON.stringify([status, posted])));")
        self.assertEqual(json.loads(run_in_node(script % handler)), ["Podání se neuložilo, složku jste nevybrali.", []])

    def test_a_pdf_the_host_did_not_write_ends_the_prepared_submission(self):
        handlers = re.search(r"let folderOfThePreparedSubmission = null;.*?\n  window\.zfoPdfFailed = .*?\n  \};\n", ui_source("shell.js"), re.S).group(0)
        script = ("const window = globalThis; let status = ''; const setStatus = text => { status = text; };"
                  "const savedStatus = (text, path) => { status = `${text} ${path}`; };"
                  "%s\nfolderOfThePreparedSubmission = '/podani'; zfoPdfFailed(); zfoPdfSaved('/jinde/x.pdf');"
                  "console.log(JSON.stringify(status));")
        self.assertEqual(json.loads(run_in_node(script % handlers)), "PDF uloženo do /jinde/x.pdf")

    SIGNING = """
    const posted = [], calls = [];
    const native = {postMessage: message => posted.push(message)}, pageData = {folder: '/formulare'};
    const queryOne = () => ({checked: true});
    let handler;
    const submissionDialog = {returnValue: 'sign', addEventListener: (event, listener) => { handler = listener; }};
    const actions = {save: () => calls.push('save')};
    let submission = {signedUnchanged: false, signedChanged: true};
    %s
    %s
    handler().then(() => {
      const waiting = signingForSubmission;
      submissionSigned();
      submissionSigned();
      console.log(JSON.stringify({calls, waiting, posted, submission}));
    });
    """

    def test_signing_from_the_dialog_goes_on_to_the_folder(self):
        page = ui_source("shell.js")
        helpers = re.search(r"let signingForSubmission = false;.*?\n  const submissionSigned = .*?\n  \};\n", page, re.S).group(0)
        listener = re.search(r"submissionDialog\.addEventListener\('close', .*?\n  \}\);\n", page, re.S).group(0)
        result = json.loads(run_in_node(self.SIGNING % (helpers, listener)))
        self.assertEqual(result["calls"], ["save"])
        self.assertTrue(result["waiting"])
        self.assertEqual(result["posted"], [{"action": "chooseSubmissionFolder", "folder": "/formulare"}])
        self.assertEqual(result["submission"], {"signedUnchanged": True, "signedChanged": False, "withPdf": True})

    def test_signing_ends_the_waiting_submission_whatever_happens(self):
        page = ui_source("shell.js")
        self.assertIn("signDialog.addEventListener('close', () => {\n    if (signDialog.returnValue === 'sign') actions.sign();\n"
                      "    else signingForSubmission = false;\n  });", page)
        self.assertIn("savedStatus('Podepsáno a uloženo jako', result.saved);\n      submissionSigned();", page)

    def test_the_menu_the_send_buttons_and_the_stopped_scripts_open_it(self):
        page = ui_source("shell.js")
        self.assertIn("'prepare-submission': () => prepareSubmission(),", page)
        self.assertIn("if ((pageData.submissionProfiles ?? []).includes(args[0])) { prepareSubmission(); return; }", page)
        self.assertIn("if (answer?.prepareSubmission) prepareSubmission();", page)
        self.assertLess(page.index("if (result.prepareSubmission) {"), page.index("if (result.refused) {"))
        self.assertNotIn("není na Macu podporováno", page)
        self.assertIn("'prepare-submission': () => setStatus('Připravit k\\u00a0odeslání jde jen formulář ZFO. PDF uložte a\\u00a0pošlete úřadu sami.'),",
                      ui_source("pdf.mjs"))
        save_menu = re.search(r'data-menu-list="save".*?</div>', ui_source("shell.html"), re.S).group(0)
        self.assertIn('<button data-action="prepare-submission">Připravit k odeslání…</button>', save_menu)


@needs_node
class AFailedCheck(unittest.TestCase):
    """Runs the message loop of ui/shell.js: a check the engine could not run still ends the waiting for it."""
    SCRIPT = """
    const window = globalThis, GlobalVars = {handlers_active: 0}, SESSION = 'x', INFO_MESSAGE = 'info', ready = true;
    const REFRESHES = new Set(), newestRefresh = new Map(), status = {textContent: ''};
    let messages = 0, refusedValue = null, checkWaiter = null;
    const enqueue = task => task(), gtk_handler_finished = () => {}, fitPage = () => {}, noteChange = () => {};
    const setStatus = text => { status.textContent = text; };
    const DOMParser = class { parseFromString(text) { return {body: {textContent: text}}; } };
    const fetch = async () => ({ok: true, json: async () => [
      {type: 'javascript', data: 'void 0'},
      {type: 'gtk', info_area: 'message_area', info_type: 'error', data: {to_display: 'check_form: chyba'}}]});
    %s
    const runCheck = () => new Promise(resolve => { checkWaiter = resolve; window.send(JSON.stringify({type: 'check_form', data: ''})); });
    const timeout = new Promise(resolve => setTimeout(() => resolve('still waiting'), 500));
    Promise.race([runCheck(), timeout]).then(found => console.log(JSON.stringify([found, status.textContent])));
    """

    def test_the_waiting_ends_without_problems_and_the_error_stays_shown(self):
        loop = re.search(r"  window\.send = message => \{.*?\n  \};", ui_source("shell.js"), re.S).group(0)
        self.assertEqual(json.loads(run_in_node(self.SCRIPT % loop)), [None, "check_form: chyba"])


@needs_node
class XadesSigning(unittest.TestCase):
    """The ZFO sign dialog's XAdES choice and the time-stamp helpers shared by the pages through ui/bridge.js."""
    BRIDGE = """
    const element = () => ({hidden: false, checked: false, disabled: false, textContent: '', value: '', listeners: {},
                            addEventListener(type, listener) { (this.listeners[type] ||= []).push(listener); }});
    const parts = {'[data-time-stamp-enabled]': element(), '[data-time-stamp-service]': element(),
                   '[data-time-stamp-unusable]': element(), '[data-time-stamp-password]': element(),
                   '[data-time-stamp-details]': element(), input: element()};
    parts['[data-time-stamp-password]'].querySelector = selector => parts[selector];
    const box = {querySelector: selector => parts[selector]};
    %s
    """

    def bridge(self, body):
        return json.loads(run_ui_scripts(["bridge.js"], self.BRIDGE % body))

    def test_a_stamp_proving_the_time_is_named_with_its_issuer(self):
        line = self.bridge("""console.log(JSON.stringify(window.zfoStampLine(
            {intact: true, proof: {kind: 'signature', at: '2026-03-02T09:30:00+00:00', issuer: 'Sectigo <TSA>'}})));""")
        self.assertIn("kvalifikované časové razítko", line)
        self.assertIn("Sectigo &lt;TSA&gt;", line)

    def test_a_stamp_that_proves_nothing_says_why(self):
        line = self.bridge("console.log(JSON.stringify(window.zfoStampLine({proof: null, stamp_problem: 'Nekvalifikované.'})));")
        self.assertIn("Časové razítko čas nepotvrzuje. Nekvalifikované.", line)
        self.assertEqual(self.bridge("console.log(JSON.stringify(window.zfoStampLine({proof: null, stamp_problem: ''})));"), "")

    def test_a_stamp_of_a_broken_signature_proves_nothing(self):
        line = self.bridge("""console.log(JSON.stringify(window.zfoStampLine(
            {intact: false, proof: {kind: 'signature', at: '2026-03-02T09:30:00+00:00', issuer: 'TSA'}})));""")
        self.assertNotIn("Čas potvrzuje", line)
        self.assertIn("nic nepotvrzuje", line)

    SIGN = """
    const TIME_STAMP_UNAVAILABLE = 424, SESSION = 's', queue = null, xadesChoice = {checked: true}, certSelect = {value: 'c'};
    const localStorage = {setItem() {}}, timeStamp = {wanted: () => ({password: null}), store: async () => {}};
    let secret = 'heslo', signingForSubmission = true, status = '', asked = false;
    const certificates = {missingPasswordMessage: () => null, remember() {}, password: () => secret, clearPassword() { secret = ''; }};
    const setStatus = text => { status = text; }, askToSignWithoutStamp = () => { asked = true; };
    const signatureRequest = (password, xades, stamp) => ({password, xades, time_stamp: stamp});
    const fetch = %s;
    const actions = {
    %s};
    actions.sign().catch(() => {}).then(() => console.log(JSON.stringify({secret, signingForSubmission, status, asked})));
    """

    def after_signing(self, fetch):
        sign = re.search(r"    sign: async .*?\n    \},\n", ui_source("shell.js"), re.S).group(0)
        return json.loads(run_in_node(self.SIGN % (fetch, sign)))

    def test_a_lost_connection_forgets_the_password_and_says_so(self):
        after = self.after_signing("async () => { throw new Error('spojeni'); }")
        self.assertEqual(after, {"secret": "", "signingForSubmission": False, "status": "Chyba: spojeni", "asked": False})

    def test_the_password_is_kept_only_to_sign_again_without_a_stamp(self):
        after = self.after_signing("async () => ({status: 424, ok: false, text: async () => 'nejde'})")
        self.assertEqual((after["secret"], after["signingForSubmission"], after["asked"]), ("heslo", True, True))
        refused = self.after_signing("async () => ({status: 400, ok: false, text: async () => 'nejde'})")
        self.assertEqual(refused, {"secret": "", "signingForSubmission": False, "status": "Chyba: nejde", "asked": False})

    def test_the_stamp_is_wanted_only_while_ticked(self):
        wanted = self.bridge("""
            const stamp = window.zfoTimeStamp(box, {service: 'public', usable: true, enabled: true}, 'session');
            const ticked = stamp.wanted();
            parts['[data-time-stamp-enabled]'].checked = false;
            console.log(JSON.stringify([ticked, stamp.wanted() ?? 'none']));""")
        self.assertEqual(wanted, [{"password": None}, "none"])

    def test_an_unusable_service_cannot_be_ticked(self):
        state = self.bridge("""
            window.zfoTimeStamp(box, {service: 'own', url: '', user: '', usable: false, enabled: true}, 'session');
            console.log(JSON.stringify([parts['[data-time-stamp-enabled]'].disabled, parts['[data-time-stamp-enabled]'].checked,
                                        parts['[data-time-stamp-unusable]'].hidden]));""")
        self.assertEqual(state, [True, False, False])

    def request(self, xades, stamp):
        line = re.search(r"  const signatureRequest = .*?;\n", ui_source("shell.js")).group(0)
        return json.loads(run_in_node(line + f"console.log(JSON.stringify(signatureRequest('heslo', {json.dumps(xades)}, {stamp})));"))

    def test_xades_with_a_stamp_asks_the_server_for_both(self):
        self.assertEqual(self.request(True, "{password: null}"), {"password": "heslo", "xades": True, "time_stamp": {"password": None}})

    def test_without_xades_no_stamp_is_asked_for(self):
        self.assertEqual(self.request(False, "{password: null}"), {"password": "heslo", "xades": False, "time_stamp": None})
        self.assertEqual(self.request(True, "undefined"), {"password": "heslo", "xades": True, "time_stamp": None})

    def test_the_dialog_offers_xades_and_the_stamp_below_it(self):
        page = ui_source("shell.html")
        dialog = re.search(r"<dialog class=\"zfo-dialog\" data-sign-dialog>.*?</dialog>", page, re.S).group(0)
        self.assertIn("Podepsat ve formátu XAdES (evropský standard)", dialog)
        self.assertLess(dialog.index("data-xades"), dialog.index("data-time-stamp"))
        self.assertIn("data-stamp-failed", page)

    def test_an_unavailable_service_asks_before_signing_without_a_stamp(self):
        sign = re.search(r"    sign: async .*?\n    \},\n", ui_source("shell.js"), re.S).group(0)
        self.assertIn("TIME_STAMP_UNAVAILABLE", sign)
        self.assertIn("askToSignWithoutStamp", sign)
        self.assertIn("submissionSigned();", sign)
        self.assertIn("localStorage.setItem('zfo-xades'", ui_source("shell.js"))
        self.assertIn("const showTimeStampChoice = () => { timeStampBox.hidden = !xadesChoice.checked; };", ui_source("shell.js"))
        self.assertIn("if (stampFailedDialog.returnValue === 'sign') { actions.sign(null); return; }", ui_source("shell.js"))

    def test_the_card_names_xades_and_the_stamp(self):
        card = re.search(r"  function signatureCard\(signature\) \{.*?\n  \}\n", ui_source("shell.js"), re.S).group(0)
        self.assertIn("Podpis ve formátu XAdES.", card)
        self.assertIn("window.zfoStampLine(signature)", card)
        self.assertIn("signature.broken_reason", card)

    def test_the_pages_share_one_stamp_line(self):
        for name in ("pdf.mjs", "container.js"):
            with self.subTest(name):
                self.assertNotIn("const stampLine", ui_source(name))
                self.assertIn("window.zfoStampLine", ui_source(name))
        self.assertNotIn("const timeStamp = (() =>", ui_source("pdf.mjs"))
