"""Keep styles from trusted organization articles local to the article."""

from html import escape

import html5lib
import tinycss2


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


def _article_rules(rules):
    for rule in rules:
        if rule.type not in ('qualified-rule', 'at-rule'):
            continue
        # A stray closing brace in a selector could end the outer @scope.
        if any(token.type == 'error' for token in rule.prelude):
            continue
        if rule.type == 'qualified-rule':
            selector = _article_selectors(rule.prelude)
            yield '%s {%s}' % (selector, tinycss2.serialize(rule.content))
        # Imports and document-wide definitions cannot be scoped to an article.
        elif (rule.type == 'at-rule' and rule.content is not None
              and rule.lower_at_keyword in ('media', 'supports', 'container')):
            nested = tinycss2.parse_rule_list(rule.content)
            yield '@%s %s {%s}' % (
                rule.lower_at_keyword, tinycss2.serialize(rule.prelude),
                ''.join(_article_rules(nested)))


def _article_element(document):
    article = document.createElement('div')
    bodies = document.getElementsByTagName('body')
    roots = [document.documentElement] + list(bodies)
    classes = ['ckanext-pages-org-article']
    styles = []
    for root in roots:
        classes.extend(root.getAttribute('class').split())
        if root.hasAttribute('style'):
            styles.append(root.getAttribute('style'))
        for attr in ('lang', 'dir'):
            if root.hasAttribute(attr):
                article.setAttribute(attr, root.getAttribute(attr))
    article.setAttribute('class', ' '.join(dict.fromkeys(classes)))
    if styles:
        article.setAttribute('style', '; '.join(styles))

    # HTML5 also places leading scripts and styles in an implicit head.
    # Keep their order without lifting descendants out of a fallback.
    head = document.getElementsByTagName('head')[0]
    for child in list(head.childNodes):
        if child.nodeName in ('style', 'script', 'noscript'):
            article.appendChild(child)
    for body in bodies:
        for child in list(body.childNodes):
            article.appendChild(child)
    return article


def _text(node):
    return ''.join(child.data for child in node.childNodes
                   if child.nodeType in (child.TEXT_NODE, child.CDATA_SECTION_NODE))


def _set_text(node, text):
    for child in list(node.childNodes):
        node.removeChild(child)
    node.appendChild(node.ownerDocument.createTextNode(text))


def _render_fragment(root, *, in_noscript=False):
    pending = list(root.childNodes)
    while pending:
        node = pending.pop()
        if node.nodeType != node.ELEMENT_NODE:
            continue
        name = node.tagName
        # With namespaceHTMLElements=False only foreign elements have a namespace.
        foreign = node.namespaceURI is not None
        if (name in ('link', 'base', 'meta')
                or (name == 'title' and node.parentNode is root)
                or (foreign and name in ('xmp', 'iframe', 'noembed', 'noframes', 'noscript'))
                or (in_noscript and name == 'noscript')):
            node.parentNode.removeChild(node)
            continue

        if name == 'noscript':
            # With scripting enabled this is raw text. Process the fallback
            # separately so its markup and styles stay inside noscript.
            source = _text(node)
            fallback = html5lib.parseFragment(
                source, treebuilder='dom', namespaceHTMLElements=False, scripting=False)
            text = _render_fragment(fallback, in_noscript=True)
            if '</noscript' in text.lower():
                text = escape(source, quote=False)
            _set_text(node, text)
        elif name == 'style' or (foreign and name == 'script'):
            text = _text(node)
            if name == 'style':
                css = ''.join(_article_rules(tinycss2.parse_stylesheet(text)))
                text = '@scope (.ckanext-pages-org-article) {\n%s\n}' % css
            # html5lib emits raw text for these tag names in every namespace.
            # Browsers decode entities in SVG and MathML, unlike HTML.
            _set_text(node, escape(text, quote=False) if foreign else text)
        else:
            if not foreign and name in ('pre', 'listing', 'textarea'):
                # The browser will consume one leading newline on reparse.
                first = node.firstChild
                if first and first.nodeType == node.TEXT_NODE and first.data.startswith('\n'):
                    first.data = '\n' + first.data
            pending.extend(node.childNodes)

    return html5lib.serialize(root, tree='dom', quote_attr_values='always',
                              omit_optional_tags=False, escape_lt_in_attrs=True)


def scope_organization_html(content):
    """Render a balanced fragment without changing the saved editor source."""
    try:
        # HTML5 error recovery retains content after stray </body> or </html>
        # without rewriting literal strings inside CSS, attributes or text.
        document = html5lib.parse(str(content), treebuilder='dom',
                                  namespaceHTMLElements=False, scripting=True)
        return _render_fragment(_article_element(document))
    except RecursionError:
        # Never pass the original styles through if a tree is too deep.
        return escape(str(content))
