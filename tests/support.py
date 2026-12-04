"""What every test file shares: the project on the import path, no downloads, and helpers several of them use.

    .venv/bin/python -I -m unittest discover -s tests                     # all tests
    .venv/bin/python -I -m unittest discover -s tests -p test_pdf.py      # one file
"""
import faulthandler
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["ZFO_OFFLINE"] = "1"  # tests never download trusted lists

import certstore  # noqa: E402
import crash_report  # noqa: E402
import update_check  # noqa: E402

_TEST_SETTINGS = tempfile.TemporaryDirectory()
crash_report.settings_path = lambda: Path(_TEST_SETTINGS.name) / crash_report.SETTINGS_FILE
certstore.config_dir = lambda: Path(_TEST_SETTINGS.name)
REAL_REFRESH_IN_BACKGROUND = update_check.refresh_in_background
update_check.refresh_in_background = lambda: None

NS = {"d": "http://software602.cz/sample"}
LONGEST_RUN_OF_ALL_TESTS_IN_SECONDS = 15 * 60
ISDS_SAMPLES = ROOT / "samples-isds"

def end_a_run_longer_than(seconds):
    # A test that never ends says nothing by itself; this writes where every thread stands and ends the run with an error.
    faulthandler.dump_traceback_later(seconds, exit=True)


end_a_run_longer_than(LONGEST_RUN_OF_ALL_TESTS_IN_SECONDS)

needs_node = unittest.skipUnless(shutil.which("node"), "needs Node.js; CI runners have it")


def run_in_node(script, *args, env=None):
    return subprocess.run(["node", "-e", script, "--", *args], capture_output=True, encoding="utf-8", check=True, env=env).stdout


def isds_sample_tool():
    if not hasattr(isds_sample_tool, "module"):
        spec = importlib.util.spec_from_file_location("make_isds_samples", ROOT / "tools/make-isds-samples.py")
        isds_sample_tool.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(isds_sample_tool.module)
    return isds_sample_tool.module


def isds_sample(name):
    return (ISDS_SAMPLES / f"{name}.zfo").read_bytes()


def page_data(page):
    return json.loads(re.search(r'<script type="application/json" data-zfo-page[^>]*>(.*?)</script>', page, re.S).group(1))


def ui_source(name):
    return (ROOT / "ui" / name).read_text(encoding="utf-8")


# Runs whole page scripts the way a page loads them, on a window without a host and a document that draws nothing.
UI_SCRIPTS_IN_NODE = """
const vm = require('node:vm'), fs = require('node:fs');
const element = () => ({style: {}, append() {}, addEventListener() {}});
const document = {addEventListener() {}, querySelector: () => null, querySelectorAll: () => [], createElement: element, head: element(), body: element()};
const context = vm.createContext({console, setTimeout, clearTimeout, process, navigator: {platform: 'Linux'}, document, URL, addEventListener() {}});
context.window = context;
for (const path of %s) vm.runInContext(fs.readFileSync(path, 'utf8'), context, {filename: path});
vm.runInContext(%s, context);
"""


def run_ui_scripts(names, script, *args):
    paths = [str(ROOT / "ui" / name) for name in names]
    return run_in_node(UI_SCRIPTS_IN_NODE % (json.dumps(paths), json.dumps(script)), *args)


FORM_WITH_STYLESHEETS = """<dsig:Signature xmlns:dsig="http://www.w3.org/2000/09/xmldsig#" Id="_1"><dsig:Object Id="_2" MimeType="text/xml">
<fo:root xmlns:fo="http://www.w3.org/1999/XSL/Format" xmlns:fm="http://software602.cz/forms" xmlns:d="http://software602.cz/sample">
<fm:formparams><fm:model><fm:instance><d:root><d:a>%s</d:a><d:b/><d:sekce><d:c/></d:sekce></d:root></fm:instance>
<fm:bind Id="k" nodeset="/d:root"><fm:bind Id="a" nodeset="d:a"/><fm:bind Id="b" nodeset="d:b"/>
<fm:bind Id="sekce" nodeset="d:sekce"><fm:bind Id="c" nodeset="d:c"/></fm:bind></fm:bind></fm:model>
%s</fm:formparams>
<fo:inline form602ct="txt" form602bind="a"/>
<fo:block form602ct="rep" form602bind="sekce" form602id="s"><fo:inline form602ct="txt" form602bind="c"/></fo:block>
<fo:inline form602ct="btn" form602bind="b" form602btnclick=%s><![CDATA[Tlacitko]]></fo:inline>
</fo:root></dsig:Object></dsig:Signature>"""
STYLESHEET = """<fm:template name="%s"><xsl:stylesheet version="1.0" xmlns:xsl="http://www.w3.org/1999/XSL/Transform"
 xmlns:msxsl="urn:schemas-microsoft-com:xslt" xmlns:js="http://www.software602.com/js" xmlns:d="http://software602.cz/sample"
 exclude-result-prefixes="d msxsl js"><msxsl:script language="%s" implements-prefix="js"><![CDATA[%s]]></msxsl:script>
<xsl:template match="/">%s</xsl:template></xsl:stylesheet></fm:template>"""


def stylesheet(name, body, functions="", language="JScript"):
    return STYLESHEET % (name, language, functions, body)


def form_with_stylesheets(script, stylesheets, value=""):
    return (FORM_WITH_STYLESHEETS % (escape(value), "".join(stylesheets), quoteattr("{" + script + "}"))).encode()


TEST_TOKEN_DIR = ROOT / "pki" / "softhsm"
TEST_TOKEN_MODULE_FILE = TEST_TOKEN_DIR / "module"
TEST_TOKEN_ENV = {
    "SOFTHSM2_CONF": str(TEST_TOKEN_DIR / "softhsm2.conf"),
    "ZFO_TEST_PKCS11_MODULE": TEST_TOKEN_MODULE_FILE.read_text().strip() if TEST_TOKEN_MODULE_FILE.exists() else "",
}
needs_test_token = unittest.skipUnless(
    TEST_TOKEN_ENV["ZFO_TEST_PKCS11_MODULE"] and Path(TEST_TOKEN_ENV["ZFO_TEST_PKCS11_MODULE"]).exists(),
    "needs the SoftHSM2 test token; run tools/make-test-pki.sh and tools/make-test-token.sh",
)
