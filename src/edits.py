"""Turn values typed into the app's evidence table back into a Borrower.

An edited value replaces the extracted one and is marked method "manual", with no
quote or document, so the memo cites it as [manual input].
"""

from src.extract import (FIELD_NAMES, TEXT_CHOICES, BOOL_FIELDS, FREE_TEXT_FIELDS,
                         borrower_from_evidence, mark_not_applicable)


def value_to_text(field, value):
    """How a field value is shown in the editable table."""
    if value is None:
        return ""
    if field in BOOL_FIELDS:
        return "yes" if value else "no"
    return str(value)


def text_to_value(field, text):
    """Turn an edited cell back into a value. Raises ValueError with a friendly message."""
    text = (text or "").strip()
    if text == "":
        return None
    if field in BOOL_FIELDS:
        if text.lower() in ("yes", "true", "y"):
            return True
        if text.lower() in ("no", "false", "n"):
            return False
        raise ValueError("{} must be yes or no".format(field))
    if field in FREE_TEXT_FIELDS:
        return text
    if field in TEXT_CHOICES:
        if text.lower() in TEXT_CHOICES[field]:
            return text.lower()
        raise ValueError("{} must be one of: {}".format(field, ", ".join(TEXT_CHOICES[field])))
    try:
        return float(text.replace(",", "").replace("$", "").replace("%", ""))
    except ValueError:
        raise ValueError("{} must be a number (US$ millions, %, or years)".format(field))


def apply_edits(name, evidence, edited_values):
    """Return (Borrower, evidence) with any changed values marked as method "manual".

    edited_values: {field: text shown in the table}. Fields whose text is unchanged keep
    their original evidence (quote, document, method).
    """
    fields_ = {}
    for field in FIELD_NAMES:
        original = evidence["fields"][field]
        text = edited_values.get(field, value_to_text(field, original["value"]))
        if text == value_to_text(field, original["value"]):
            fields_[field] = original
        else:
            value = text_to_value(field, text)
            fields_[field] = {"value": value, "quote": None, "document": None,
                              "method": "manual" if value is not None else "missing"}
    # An edit can change what is needed (e.g. launch status no longer "operational"),
    # so re-label empty fields as missing or not applicable.
    new_evidence = mark_not_applicable(dict(evidence, fields=fields_))
    borrower = borrower_from_evidence(dict(new_evidence, borrower=name))
    return borrower, new_evidence


def changed_values(evidence, edited_values):
    """Only the fields whose text differs from the extracted value: {field: new text}."""
    return {f: text for f, text in edited_values.items()
            if text != value_to_text(f, evidence["fields"][f]["value"])}
