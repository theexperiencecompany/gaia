"""A page element as the page itself describes it: the facts every final-step and user-only rule reads.

FACTS is the one script that reads them; the browser host runs it on the element a click
or a key would reach, and irreversible.py / user_only.py decide from what it returns.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, TypeAdapter

#: The text around a control is read outwards until it is at least this long, and never past the limit.
SURROUNDINGS_ENOUGH_CHARS = 80
SURROUNDINGS_MAX_CHARS = 600

# A field's label names it (aria-label, <label>, placeholder), never what was typed in it. method is a
# link's non-GET verb (Rails' data-method, htmx); href is "" for a link only the page's script acts on;
# opens marks a control that shows more. A form's toggle_texts and default_button (Enter's) are read too.
FACTS = """const facts = (e, withDefault = true) => {
  if (!e || e.nodeType !== 1) return null;
  const text = el => ((el && (el.innerText || el.textContent)) || '').trim();
  const attr = (el, name) => (el.getAttribute(name) || '').trim();
  const toggleTexts = el => [el.getAttribute('aria-label'), ...[...(el.labels || [])].map(text),
    text(el.closest('label'))].filter(Boolean);
  const tag = e.tagName.toLowerCase();
  const type = attr(e, 'type').toLowerCase();
  const control = tag === 'button' ||
    (tag === 'input' && ['submit', 'image', 'button', 'reset'].includes(type));
  const field = !control && (['input', 'textarea', 'select'].includes(tag) || e.isContentEditable);
  const named = field
    ? [...(e.labels || [])].map(text).join(' ') || attr(e, 'placeholder') || attr(e, 'aria-placeholder')
    : text(e) || (tag === 'input' ? e.value : '');
  const verb = attr(e, 'data-method') ||
    ['post', 'put', 'patch', 'delete'].find(v => e.hasAttribute('hx-' + v)) || '';
  const form = e.form || e.closest('form');
  const button = form && withDefault && form.querySelector(
    'button[type=submit], button:not([type]), input[type=submit], input[type=image]');
  // Where the form goes, as its page states it; '' when it goes nowhere or only the page's script knows.
  const sends = (owner, pressed) => {
    const said = name => (pressed && attr(pressed, 'form' + name)) || attr(owner, name);
    const action = said('action'), method = (said('method') || 'get').toUpperCase();
    const url = URL.parse(action || e.ownerDocument.URL, e.ownerDocument.baseURI);
    if ((!action && !said('method')) || method === 'DIALOG' || !url || !/^https?:$/.test(url.protocol)) return '';
    return `${method} ${url.host === e.ownerDocument.location.host ? '' : url.host}${url.pathname}`;
  };
  return {
    tag,
    input_type: type,
    role: attr(e, 'role').toLowerCase(),
    label: (attr(e, 'aria-label') || named || attr(e, 'title')).trim(),
    toggle_texts: toggleTexts(e),
    editable: !!e.isContentEditable,
    method: verb.toLowerCase(),
    href: tag === 'a' && /^https?:/.test(e.href) && !attr(e, 'href').startsWith('#') ? e.href : '',
    opens: tag === 'summary' || (!!e.getAttribute('aria-haspopup') && attr(e, 'aria-haspopup') !== 'false') ||
      e.hasAttribute('aria-expanded'),
    document_url: e.ownerDocument.URL,
    frame_src: ['iframe', 'frame'].includes(tag) ? attr(e, 'src') : '',
    ancestry: (() => {
      const marks = [];
      for (let a = e, depth = 0; a && a.nodeType === 1 && depth < 8; a = a.parentElement, depth++) {
        marks.push(...[attr(a, 'id'), ...attr(a, 'class').split(/\\s+/)].filter(Boolean).map(m => m.toLowerCase()));
      }
      return marks;
    })(),
    error_code: text(e.ownerDocument.querySelector('.error-code, #error-code')),
    autocomplete: attr(e, 'autocomplete').toLowerCase(),
    inputmode: attr(e, 'inputmode').toLowerCase(),
    max_length: field && e.maxLength > 0 ? e.maxLength : 0,
    form: form && {
      fields: [...form.querySelectorAll('input, select, textarea')].map(f => ({
        type: f.tagName === 'INPUT' ? (attr(f, 'type').toLowerCase() || 'text') : f.tagName.toLowerCase(),
        autocomplete: attr(f, 'autocomplete').toLowerCase(),
      })),
      frames: form.querySelectorAll('iframe').length,
      sends: sends(form, control ? e : button),
      default_button: facts(button, false),
      toggle_texts: [...form.querySelectorAll(
        'input[type=checkbox], input[type=radio], [role=checkbox], [role=switch], [role=radio]')]
        .flatMap(toggleTexts),
    },
  };
};"""
#: Facts of the element a CDP Runtime.callFunctionOn runs on.
ELEMENT_FACTS_FUNCTION = f"function() {{ {FACTS} return facts(this); }}"
#: Facts of every field of the document a CDP Runtime.evaluate runs in.
FIELD_FACTS_SCRIPT = f"(() => {{ {FACTS} return [...document.querySelectorAll('input, textarea')].map(e => facts(e)); }})()"
#: What the judge reads around a control whose own facts settle nothing: the page's title and the text
#: of the nearest block that says more than the control does. Bounded: a list item, not the list.
SURROUNDINGS_FUNCTION = f"""function() {{
  const text = e => ((e && e.innerText) || '').replace(/\\s+/g, ' ').trim();
  let around = text(this);
  for (let e = this.parentElement; e && around.length < {SURROUNDINGS_ENOUGH_CHARS}; e = e.parentElement) {{
    const more = text(e);
    if (more.length > {SURROUNDINGS_MAX_CHARS} && around) break;
    around = more;
  }}
  return {{title: this.ownerDocument.title.slice(0, 200), around: around.slice(0, {SURROUNDINGS_MAX_CHARS}),
    markup: this.outerHTML.slice(0, 300)}};
}}"""
#: The type attribute of a password <input>.
PASSWORD_INPUT_TYPE = "password"  # nosec B105 -- an <input> type, not a credential


class FormField(BaseModel):
    """One control in a form, as its type ("textarea", "email", "hidden", ...) and autocomplete hint."""

    model_config = ConfigDict(frozen=True)

    type: str
    autocomplete: str


class PageForm(BaseModel):
    """The form an element belongs to: its controls, its frames (card fields) and the button Enter presses."""

    model_config = ConfigDict(frozen=True)

    fields: tuple[FormField, ...]
    frames: int
    default_button: PageElement | None
    #: The texts that may label its checkboxes and switches, as PageElement.toggle_texts reads each.
    toggle_texts: tuple[str, ...]
    #: How and where it goes ("POST /orders"), its values aside; "" when the page does not state it.
    sends: str = ""


class PageElement(BaseModel):
    """One element as the page reads it (FACTS)."""

    model_config = ConfigDict(frozen=True)

    tag: str
    #: Lower-cased type attribute ("" when absent).
    input_type: str
    #: Lower-cased role attribute ("" when absent).
    role: str
    label: str
    #: The texts that may label a checkbox or switch: its aria-label, its <label>s.
    toggle_texts: tuple[str, ...]
    #: Whether it is contenteditable: it takes typing like a field.
    editable: bool
    #: A link's non-GET method ("post", "delete"), "" for a plain link or any other element.
    method: str
    #: The URL of the document it lives in: a frame's own, or the browser's error page (chrome-error://).
    document_url: str
    #: A frame's src, "" for any other element.
    frame_src: str
    #: The ids and class names of it and its nearest ancestors, lower-cased (a widget's container marks it).
    ancestry: tuple[str, ...]
    #: The code the browser's own error page shows (NET::ERR_CERT_AUTHORITY_INVALID), "" elsewhere.
    error_code: str
    #: Its own autocomplete hint (one-time-code, current-password, ...), lower-cased.
    autocomplete: str
    #: Its inputmode (numeric for a code field), lower-cased.
    inputmode: str
    #: A field's maxlength, 0 when it sets none.
    max_length: int
    form: PageForm | None
    #: The name of the label clicked to reach it, "" for one reached any other way.
    clicked_label: str = ""
    #: Where a link goes, "" when it goes nowhere by itself (no address, "#", javascript:).
    href: str = ""
    #: Whether the page says it only shows more: a summary, or a menu, popup or section control.
    opens: bool = False

    @property
    def is_password(self) -> bool:
        """Whether it is a password field."""
        return self.input_type == PASSWORD_INPUT_TYPE


class Surroundings(BaseModel):
    """What a page shows around a control (SURROUNDINGS_FUNCTION), and the start of its own markup."""

    model_config = ConfigDict(frozen=True)

    title: str
    around: str
    markup: str


PAGE_ELEMENT: TypeAdapter[PageElement | None] = TypeAdapter(PageElement | None)
PAGE_FIELDS: TypeAdapter[list[PageElement]] = TypeAdapter(list[PageElement])
