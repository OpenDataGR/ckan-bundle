import html5lib
import pytest
import tinycss2
from lxml import html

from ckanext.pages.organization_content import clean_organization_source, scope_organization_html


def test_organization_article_keeps_local_table_styles_and_anchors():
    source = """
        <p><style type="text/css">
            body { max-width: 980px; margin: 2rem auto; }
            th, td { padding: .55rem; }
            @media (max-width: 600px) { table { width: 100%; } }
        </style></p>
        <a href="#quality-flags">Flags</a>
        <section id="quality-flags"><table>
            <tr><td><code>prcp_qc</code></td></tr>
        </table></section>
    """
    article = html.fromstring(scope_organization_html(source))
    assert article.get('class') == 'ckanext-pages-org-article'
    assert article.find('.//a').get('href') == '#quality-flags'
    assert article.find('.//section').get('id') == 'quality-flags'
    assert article.find('.//td/code').text == 'prcp_qc'
    sheet, = tinycss2.parse_stylesheet(article.find('.//style').text)
    assert sheet.lower_at_keyword == 'scope'
    scope = tinycss2.serialize(sheet.prelude).strip()
    assert scope == '(.ckanext-pages-org-article)'
    css = tinycss2.serialize(sheet.content)
    assert ':scope { max-width: 980px;' in css
    assert 'th, td { padding: .55rem;' in css
    assert '@media' in css and 'table { width: 100%;' in css


def test_document_styles_cannot_escape_through_links_imports_or_stray_braces():
    source = """
        <link rel="stylesheet" href="theme.css">
        <meta name="viewport" content="width=980">
        <style>
            @import "theme.css";
            @font-face { font-family: Inter; src: url(font.woff); }
            section { margin: 1em; } } .masthead { display: none; }
        </style>
        <p style="color: green">Text &amp; data</p>
    """
    rendered = scope_organization_html(source)
    assert 'theme.css' not in rendered
    assert 'viewport' not in rendered
    assert '@font-face' not in rendered
    style = html.fromstring(rendered).find('style')
    sheet, = tinycss2.parse_stylesheet(style.text)
    assert sheet.lower_at_keyword == 'scope'
    assert 'section' in tinycss2.serialize(sheet.content)
    assert '<p style="color: green">Text &amp; data</p>' in rendered


def test_pasted_document_keeps_head_styles_in_order_and_only_one_body():
    source = """<!doctype html><html>
      <head>
        <title>Original document</title>
        <meta charset="windows-1252">
        <style>body {color: navy}</style>
        <style>td {padding: 1em}</style>
      </head>
      <body><p>Δήμος Καβάλας</p><style>td {padding: 2em}</style></body>
    </html>"""
    rendered = scope_organization_html(source)
    article = html.fromstring(rendered)
    assert '<body' not in rendered and '<title' not in rendered
    assert article.find('p').text == 'Δήμος Καβάλας'
    styles = [style.text for style in article.iter('style')]
    assert len(styles) == 3
    assert all(css.startswith('@scope (') for css in styles)
    assert ':scope {color: navy}' in styles[0]
    assert 'padding: 1em' in styles[1]
    assert 'padding: 2em' in styles[2]


def test_pasted_document_without_body_does_not_break_rendering():
    source = '<html><head><style>body {color: navy}</style></head></html>'
    article = html.fromstring(scope_organization_html(source))
    assert article.tag == 'div'
    assert ':scope {color: navy}' in article.find('style').text


def test_leading_style_preserves_following_html5_sections():
    source = (
        '<style>th {padding: 1em}</style>'
        '<header><a href="#qc">Quality checks</a></header>'
        '<section id="qc"><table><tr><th>Code</th></tr></table></section>'
    )
    article = html.fromstring(scope_organization_html(source))
    assert article.find('header/a').get('href') == '#qc'
    assert article.find('section').get('id') == 'qc'
    assert article.find('section/table//th').text == 'Code'


def test_grouped_root_selectors_preserve_function_arguments():
    source = '<style>html, body, :root, :is(th, td) {color: navy}</style>'
    style = html.fromstring(scope_organization_html(source)).find('style')
    assert ':scope, :is(th, td) {color: navy}' in style.text


@pytest.mark.parametrize('selector, expected', [
    ('HTML', ':scope'),
    ('html > body', ':scope'),
    ('html body .x', ':scope .x'),
    ('html .x', ':scope .x'),
    ('html>body>p', ':scope>p'),
    ('body > section', ':scope > section'),
    ('body table', ':scope table'),
    (':root table', ':scope table'),
    (':ROOT > BODY.dark p', ':scope.dark p'),
    ('body.dark p', ':scope.dark p'),
    ('body::before', ':scope::before'),
    ('html /* comment */ body p', ':scope p'),
    ('body-wrapper', 'body-wrapper'),
    ('bodyx', 'bodyx'),
    ('.body', '.body'),
    ('.x body', '.x body'),
    (':rooted', ':rooted'),
    (':is(body, html)', ':is(body, html)'),
    ('[data-label="body, html"]', '[data-label="body, html"]'),
    ('body|table', 'body|table'),
])
def test_only_leading_document_selectors_target_the_article(selector, expected):
    source = '<style>%s {color: navy}</style>' % selector
    style = html.fromstring(scope_organization_html(source)).find('style')
    assert style.text.splitlines()[1] == expected + ' {color: navy}'


def test_document_selectors_in_nested_rules():
    source = (
        '<style>@media print { @supports (display: grid) { @container (width > 20em) {'
        'body :is(th, td), html > body table {color: navy}'
        '} } }</style>'
    )
    style = html.fromstring(scope_organization_html(source)).find('style')
    assert ':scope :is(th, td), :scope table {color: navy}' in style.text


def test_pasted_document_keeps_presentation_attributes_only_on_article():
    source = (
        '<html class="doc" lang="el" dir="rtl" style="color: red">'
        '<body id="original" class="doc dark" dir="ltr" style="color: navy" onload="init()">'
        '<p>Δήμος Καβάλας</p></body></html>'
    )
    article = html.fromstring(scope_organization_html(source))
    assert article.attrib == {
        'class': 'ckanext-pages-org-article doc dark',
        'lang': 'el',
        'dir': 'ltr',
        'style': 'color: red; color: navy',
    }


def test_orphan_document_end_tags_keep_text_and_later_elements():
    source = '<p>α</p></BODY>β<p>γ</p></html><div>δ</div>'
    article = html.fromstring(scope_organization_html(source))
    assert article.text_content() == 'αβγδ'
    assert article.find('div').text == 'δ'


def test_literal_end_tags_in_css_attributes_and_text_are_preserved():
    source = (
        '<p title="</body>">Example</p>'
        '<style>p::before {content: "</html>"}</style>'
        '<textarea>example </body></textarea>'
    )
    article = html.fromstring(scope_organization_html(source))
    assert article.find('p').get('title') == '</body>'
    assert 'content: "</html>"' in article.find('style').text
    assert article.find('textarea') is None


def test_removing_metadata_and_inline_svg_preserves_surrounding_text():
    source = (
        '<p>One<link href="theme.css"><meta name="viewport"><base href="/"> two</p>'
        '<svg><title>Map</title><style>path {fill: navy}</style></svg>'
    )
    article = html.fromstring(scope_organization_html(source))
    assert not article.xpath('.//link | .//meta | .//base')
    assert article.find('p').text_content() == 'One two'
    assert article.find('svg') is None


def test_deeply_nested_article_retains_content():
    source = '<div>' * 300 + '<p>Deep content</p>' + '</div>' * 300
    assert '<p>Deep content</p>' in scope_organization_html(source)


def _read_article(rendered, scripting=True):
    return html5lib.parseFragment(
        rendered, namespaceHTMLElements=False, scripting=scripting
    )[0]


@pytest.mark.parametrize('document', [False, True])
def test_scripts_are_removed_from_head_and_body_but_styles_remain(document):
    head = '<script src="chart.js" defer></script><style>body {color: navy}</style>'
    body = '<p>Chart</p><script type="application/json">[1, 2]</script>'
    source = head + body
    if document:
        source = '<html><head>%s</head><body>%s</body></html>' % (head, body)
    article = _read_article(scope_organization_html(source))
    assert [node.tag for node in article] == ['style', 'p']
    assert ':scope {color: navy}' in article[0].text
    assert article[1].text == 'Chart'


@pytest.mark.parametrize('prefix', ['', '<p>Chart</p>'])
def test_noscript_fallback_is_removed_in_both_parsing_modes(prefix):
    source = (
        prefix + '<noscript><style>body {color: navy}</style>'
        '<p>&lt;/noscript&gt; &amp; &lt;em&gt;example&lt;/em&gt;</p></noscript><p>Article</p>'
    )
    rendered = scope_organization_html(source)
    for scripting in (True, False):
        article = _read_article(rendered, scripting)
        assert article.find('noscript') is None
        assert article.find('.//style') is None
        assert article.find('.//em') is None
        assert article.findall('p')[-1].text == 'Article'


@pytest.mark.parametrize('root', ['svg', 'math'])
@pytest.mark.parametrize('tag', ['style', 'script'])
def test_foreign_content_cannot_become_html_on_reparse(root, tag):
    source = (
        '<{root}><{tag}>g::after {{content: "&lt;title&gt;Legend&lt;/title&gt;"}}'
        '</{tag}></{root}>'
    ).format(root=root, tag=tag)
    article = _read_article(scope_organization_html(source))
    assert len(article) == 0
    assert not article.text


@pytest.mark.parametrize('root', ['svg', 'math'])
def test_html_raw_text_elements_are_omitted_in_foreign_content(root):
    tags = ('xmp', 'iframe', 'noembed', 'noframes', 'noscript')
    children = ''.join('<{0}>example</{0}>'.format(tag) for tag in tags)
    source = '<{0}>{1}</{0}><iframe title="Map"></iframe>'.format(root, children)
    article = _read_article(scope_organization_html(source))
    assert len(article) == 0


@pytest.mark.parametrize('tag', ['pre', 'listing'])
def test_initial_blank_line_survives_html5_reparse(tag):
    source = '<{0}>\n\nExample</{0}>'.format(tag)
    assert _read_article(scope_organization_html(source)).find(tag).text == '\nExample'


@pytest.mark.parametrize('prepare', [scope_organization_html, clean_organization_source])
def test_article_policy_removes_active_content_and_keeps_formatting(prepare):
    source = (
        '<script src="/chart.js"></script><header id="top" class="weather">'
        '<nav aria-label="Sections"><a href="#qc">Quality</a></nav></header>'
        '<section id="qc" data-module="widget" onclick="handler()">'
        '<a href="javascript:void(0)">Link</a>'
        '<img src="/station.png" onerror="handler()" alt="Station">'
        '<video controls poster="/still.jpg"><source src="/rain.mp4" type="video/mp4"></video>'
        '<object data="/file">Fallback</object><embed src="/file"></section>'
    )
    article = html.fragment_fromstring(prepare(source), create_parent=True)
    assert not article.xpath('.//script | .//object | .//embed | .//*[@onclick or @onerror or @data-module]')
    assert article.find('.//header').get('class') == 'weather'
    assert article.find('.//nav').get('aria-label') == 'Sections'
    assert article.find('.//nav/a').get('href') == '#qc'
    assert article.find('.//section').get('id') == 'qc'
    assert article.find('.//section/a').get('href') is None
    assert article.find('.//img').get('src') == '/station.png'
    assert article.find('.//video/source').get('src') == '/rain.mp4'


def test_resaving_pasted_document_keeps_one_wrapper_and_unscoped_styles():
    source = (
        '<html lang="el"><head><style>body.dark { color: navy; }</style></head>'
        '<body class="dark" style="line-height: 1.6"><p>MeteoKav</p></body></html>'
    )
    saved = clean_organization_source(source)
    assert clean_organization_source(saved) == saved
    assert 'body.dark' in saved and '@scope' not in saved
    article = html.fromstring(scope_organization_html(saved))
    assert article.get('class') == 'ckanext-pages-org-article dark'
    assert article.get('lang') == 'el'
    assert article.get('style') == 'line-height: 1.6'
    assert article.find('div') is None
    assert ':scope.dark' in article.find('style').text


def test_css_filter_keeps_layout_and_removes_only_disallowed_declarations():
    source = (
        '<style>@import "theme.css"; body {display:grid; behavior: url(/file); color:navy}'
        'td {padding:.55rem .75rem; background:url("/station.png")}</style>'
        '<p style="color: green; width:expression(1); margin: 2rem auto">Text</p>'
    )
    for result in (clean_organization_source(source), scope_organization_html(source)):
        assert 'behavior' not in result and 'expression' not in result
        assert 'theme.css' not in result
        assert 'display:grid' in result and 'color:navy' in result
        assert 'padding:.55rem .75rem' in result and '/station.png' in result
        assert 'color: green' in result and 'margin: 2rem auto' in result


_VIEW = '/dataset/rain/resource/12345678-1234-1234-1234-123456789abc/view/abcdefab-1234-1234-1234-123456789abc'


@pytest.mark.parametrize('prefix', ['', '/el', 'https://portal.example', 'https://portal.example/en'])
def test_local_ckan_view_survives_save_and_display(prefix):
    src = prefix + _VIEW
    source = '<iframe src="%s" data-ckan-view-embed="true" width="100%%" srcdoc="preview"></iframe>' % src
    saved = clean_organization_source(source, 'https://portal.example')
    frame = html.fromstring(scope_organization_html(saved, 'https://portal.example')).find('iframe')
    assert frame.get('src') == src
    assert frame.get('data-ckan-view-embed') == 'true'
    assert frame.get('width') == '100%'
    assert 'srcdoc' not in frame.attrib


@pytest.mark.parametrize('src', [
    'https://other.example' + _VIEW, '//other.example' + _VIEW, _VIEW + '?preview=1',
    'https://portal.example/other', '/dataset/other', '', _VIEW + '/extra',
])
def test_only_saved_portal_views_can_be_embedded(src):
    source = '<iframe src="%s" data-ckan-view-embed="true"></iframe><p>After</p>' % src
    assert clean_organization_source(source, 'https://portal.example') == '<p>After</p>'
    assert '<iframe' not in scope_organization_html(source, 'https://portal.example')
