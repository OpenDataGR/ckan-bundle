"""Prepare organization HTML for storage, editing and display."""

from html import escape

import html5lib
import tinycss2

from ckanext.pages.html_sanitizer import clean_declarations, cleaner, is_resource_view


_ARTICLE = 'ckanext-pages-org-article'


def _skip_space(tokens, index):
    while index < len(tokens) and tokens[index].type in ('whitespace', 'comment'):
        index += 1
    return index


def _is_element(tokens, index, name):
    return (index < len(tokens) and tokens[index].type == 'ident'
            and tokens[index].lower_value == name
            and tokens[index + 1:index + 2] != ['|'])  # Namespace prefix


def _scope_selector(tokens):
    """Map a leading document root to the article, leaving its suffix intact."""
    start = _skip_space(tokens, 0)
    if _is_element(tokens, start, 'body'):
        end = start + 1
    else:
        if _is_element(tokens, start, 'html'):
            end = start + 1
        elif tokens[start:start + 1] == [':'] and _is_element(tokens, start + 1, 'root'):
            end = start + 2
        else:
            return tinycss2.serialize(tokens).strip()

        # Both html and body are represented by the same article element.
        index = _skip_space(tokens, end)
        if tokens[index:index + 1] == ['>']:
            index = _skip_space(tokens, index + 1)
        if _is_element(tokens, index, 'body'):
            end = index + 1

    return ':scope' + tinycss2.serialize(tokens[end:]).rstrip()


def _article_selectors(tokens):
    # Split on top-level commas only. Commas in :is() or attributes belong
    # to the selector and are already grouped by tinycss2.
    groups = [[]]
    for token in tokens:
        if token == ',':
            groups.append([])
        else:
            groups[-1].append(token)
    return ', '.join(dict.fromkeys(_scope_selector(group) for group in groups))


def _article_rules(rules, scoped):
    for rule in rules:
        if rule.type not in ('qualified-rule', 'at-rule'):
            if not scoped and rule.type in ('whitespace', 'comment'):
                yield rule.serialize()
            continue
        # A stray closing brace in a selector could end the outer @scope.
        if any(token.type == 'error' for token in rule.prelude):
            continue
        if rule.type == 'qualified-rule':
            selector = (_article_selectors(rule.prelude) + ' ' if scoped
                        else tinycss2.serialize(rule.prelude))
            yield '%s{%s}' % (selector, clean_declarations(rule.content))
        # Imports and document-wide definitions cannot be scoped to an article.
        elif (rule.type == 'at-rule' and rule.content is not None
              and rule.lower_at_keyword in ('media', 'supports', 'container')):
            nested = tinycss2.parse_rule_list(rule.content)
            yield '@%s%s{%s}' % (
                rule.lower_at_keyword, tinycss2.serialize(rule.prelude),
                ''.join(_article_rules(nested, scoped)))


def _article_element(document, scoped):
    article = document.createElement('div')
    bodies = document.getElementsByTagName('body')
    roots = [document.documentElement] + list(bodies)
    classes = []
    styles = []
    for root in roots:
        classes.extend(root.getAttribute('class').split())
        if root.hasAttribute('style'):
            styles.append(root.getAttribute('style'))
        for attr in ('lang', 'dir'):
            if root.hasAttribute(attr):
                article.setAttribute(attr, root.getAttribute(attr))
    if styles:
        article.setAttribute('style', '; '.join(styles))

    # A pasted document may carry presentation attributes on html/body.
    # Keep those on a single div across editor round trips. Ordinary HTML
    # fragments only need the article wrapper at display time.
    head = document.getElementsByTagName('head')[0]
    children = [child for child in head.childNodes if child.nodeName == 'style']
    for body in bodies:
        children.extend(body.childNodes)
    if classes or article.hasAttributes():
        article.setAttribute('class', ' '.join(dict.fromkeys([_ARTICLE] + classes)))
    elif scoped:
        elements = [child for child in children if child.nodeType == child.ELEMENT_NODE
                    or (child.nodeType == child.TEXT_NODE and child.data.strip())]
        if (len(elements) == 1 and elements[0].nodeName == 'div'
                and _ARTICLE in elements[0].getAttribute('class').split()):
            return elements[0]
        article.setAttribute('class', _ARTICLE)
    else:
        article = document.createDocumentFragment()
    for child in children:
        article.appendChild(child)
    return article


def _text(node):
    return ''.join(child.data for child in node.childNodes
                   if child.nodeType in (child.TEXT_NODE, child.CDATA_SECTION_NODE))


def _set_text(node, text):
    for child in list(node.childNodes):
        node.removeChild(child)
    node.appendChild(node.ownerDocument.createTextNode(text))


def _render_fragment(root, scoped, site_url):
    pending = list(root.childNodes)
    while pending:
        node = pending.pop()
        if node.nodeType != node.ELEMENT_NODE:
            continue
        name = node.tagName
        # Avoid reinterpreting foreign elements or scripting-dependent fallback
        # text as HTML when serializing the document for the final sanitizer.
        if node.namespaceURI is not None or name in ('script', 'noscript', 'template'):
            node.parentNode.removeChild(node)
        elif name == 'iframe':
            if not is_resource_view(node.getAttribute('src'), site_url):
                node.parentNode.removeChild(node)
            else:
                _set_text(node, '')
        elif name == 'style':
            rules = tinycss2.parse_stylesheet(_text(node))
            css = ''.join(_article_rules(rules, scoped))
            if scoped:
                css = '@scope (.%s) {\n%s\n}' % (_ARTICLE, css)
            # CSS serialization must never produce an HTML raw-text end tag.
            if '</style' in css.lower():
                css = css.replace('</', r'<\/')
            _set_text(node, css)
        else:
            if name in ('pre', 'listing'):
                # Both the sanitizer and the browser consume a leading newline.
                first = node.firstChild
                if first and first.nodeType == node.TEXT_NODE and first.data.startswith('\n'):
                    first.data = '\n\n' + first.data
            pending.extend(node.childNodes)

    fragment = html5lib.serialize(
        root, tree='dom', quote_attr_values='always',
        omit_optional_tags=False, escape_lt_in_attrs=True)
    # Sanitize after all transformations, including HTML5 error recovery.
    return cleaner(site_url).clean(fragment)


def _prepare_html(content, scoped, site_url):
    if not content:
        return ''
    try:
        # HTML5 error recovery retains content after stray </body> or </html>.
        document = html5lib.parse(str(content), treebuilder='dom',
                                  namespaceHTMLElements=False, scripting=True)
        return _render_fragment(_article_element(document, scoped), scoped, site_url)
    except RecursionError:
        # Never pass the original markup through if a tree is too deep.
        return escape(str(content))


def clean_organization_source(content, site_url=''):
    """Return sanitized editor HTML, without applying display-only CSS scope."""
    return _prepare_html(content, False, site_url)


def scope_organization_html(content, site_url=''):
    """Sanitize the final HTML after Markdown conversion and CSS scoping."""
    return _prepare_html(content, True, site_url)
