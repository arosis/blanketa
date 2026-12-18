#*    This library is free software; you can redistribute it and/or
#*    modify it under the terms of the GNU Library General Public
#*    License as published by the Free Software Foundation; either
#*    version 2 of the License, or (at your option) any later version.
#*
#*    This library is distributed in the hope that it will be useful,
#*    but WITHOUT ANY WARRANTY; without even the implied warranty of
#*    MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the GNU
#*    Library General Public License for more details.
#*
#*    Written in December 2026 by Richard Winkler Bejr for "Blanketa".

import re

from lxml import etree

from . import ns

SENDING_METHODS = {"soap", "http", "govtalk", "email"}
LOGOUT_MARKS = ("processLogout", "isds_send_get")
NOT_SENDING_PREFIXES = ("save_", "load_")
ISDS_NAMESPACE_PREFIX = "http://isds.czechpoint.cz/"
DATA_BOX_ID = re.compile(r"[a-z0-9]{7}")
LONGEST_SUBJECT = 255


def is_submission_profile(submit_node):
  method = (submit_node.get("method") or "").lower()
  action = submit_node.get("action") or ""
  identifier = submit_node.get("Id") or ""
  return (method in SENDING_METHODS and not any(mark in action for mark in LOGOUT_MARKS)
          and not identifier.startswith(NOT_SENDING_PREFIXES))


def submission_profiles(fo_root):
  return [node.get("Id") for node in fo_root.iter(ns.FM + "submit") if is_submission_profile(node)]


def _envelope_text(data_root, local_name):
  for element in data_root.iter(etree.Element):
    name = etree.QName(element)
    if name.localname == local_name and (name.namespace or "").startswith(ISDS_NAMESPACE_PREFIX):
      return " ".join("".join(element.itertext()).split())
  return ""


def recipient(data_root):
  databox = _envelope_text(data_root, "dbIDRecipient")
  subject = _envelope_text(data_root, "dmAnnotation")[:LONGEST_SUBJECT].strip()
  return {"databox": databox if DATA_BOX_ID.fullmatch(databox) else None, "subject": subject or None}


def is_email_confirmation(caption):
  return re.search(r"e-?mail", caption or "", re.I) is not None
