"""The languages of a finished app: one module per language, each with NAME (in that language) and WORDS. ``en`` is the original.

A new language: copy ``en.py``, translate the texts, and add it here and to ``WINDOWS`` when Windows has it.
"""
from . import ar, en, es, fr, id as indonesian, ja, ko, pt, ru, zh

LANGUAGES = {'en': en, 'fr': fr, 'ar': ar, 'es': es, 'pt': pt, 'ru': ru, 'id': indonesian, 'zh': zh, 'ja': ja, 'ko': ko}
# the first part of the language number of Windows (PRIMARYLANGID)
WINDOWS = {0x09: 'en', 0x0c: 'fr', 0x01: 'ar', 0x0a: 'es', 0x16: 'pt', 0x19: 'ru', 0x21: 'id', 0x04: 'zh', 0x11: 'ja', 0x12: 'ko'}


def table():
    """What goes into an app. A text that a language does not have is shown in English."""
    return {code: {'name': module.NAME, 'words': {**en.WORDS, **module.WORDS}} for code, module in LANGUAGES.items()}
