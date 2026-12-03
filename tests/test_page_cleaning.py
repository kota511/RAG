"""The web page cleaner keeps the article text and drops page clutter."""
import pytest

from app.documents import extract_text_from_html

ARTICLE = "<p>Octopuses have three hearts and blue blood.</p>"


@pytest.mark.parametrize(
    "clutter",
    [
        '<footer>Privacy policy Contact us</footer>',
        '<aside>Related stories</aside>',
        '<div role="navigation">Home About</div>',
        '<div id="cookie-banner">We use cookies. Accept all</div>',
        '<div class="gdpr-consent">Manage choices</div>',
        '<a class="mw-jump-link" href="#c">Jump to content</a>',
        '<div id="p-lang-btn" class="vector-dropdown"><ul><li>Deutsch</li><li>Français</li></ul></div>',
        '<ol class="references"><li>Smith J (2001). A paper.</li></ol>',
        '<table class="navbox"><tr><td>Botany Ecology</td></tr></table>',
        '<div class="share-buttons">Share on X</div>',
        '<div hidden>Hidden text</div>',
        '<span aria-hidden="true">Icon label</span>',
        '<button>Subscribe</button>',
    ],
)
def test_clutter_is_dropped(clutter):
    text = extract_text_from_html(f"<html><body>{clutter}{ARTICLE}</body></html>".encode())
    assert text == "Octopuses have three hearts and blue blood."


def test_nested_clutter_ends_at_its_own_end_tag():
    html = '<div class="sidebar"><div>Menu</div><div>Links</div></div>' + ARTICLE
    assert extract_text_from_html(html.encode()) == "Octopuses have three hearts and blue blood."


def test_citation_markers_are_dropped():
    html = '<p>Plants make oxygen.<sup class="reference">[2]</sup></p>'
    assert extract_text_from_html(html.encode()) == "Plants make oxygen."


def test_page_wide_class_words_do_not_hide_the_page():
    # Wikipedia puts "toc" and "menu" in the class of <html>.
    html = f'<html class="vector-toc-available vector-menu-x"><body class="menu"><main class="toc">{ARTICLE}</main></body></html>'
    assert extract_text_from_html(html.encode()) == "Octopuses have three hearts and blue blood."


def test_header_inside_article_keeps_the_title():
    html = f"<article><header><h1>Octopus</h1></header>{ARTICLE}</article>"
    assert extract_text_from_html(html.encode()) == "Octopus\nOctopuses have three hearts and blue blood."


def test_clutter_word_on_a_page_wrapper_falls_back_to_basic_cleaning():
    html = f'<script>var x = 1;</script><div id="page" class="has-sidebar">{ARTICLE * 3}</div>'
    text = extract_text_from_html(html.encode())
    assert text.count("Octopuses") == 3
    assert "var x" not in text


def test_links_and_bold_stay_inside_their_sentence():
    html = '<p>Plants, <a href="/a">algae</a> and <b>cyanobacteria</b>, use <i>light</i>.</p><h2>Next</h2><p>More.</p>'
    assert extract_text_from_html(html.encode()) == "Plants, algae and cyanobacteria, use light.\nNext\nMore."


def test_line_break_and_list_items_start_new_lines():
    html = "<p>One<br>Two</p><ul><li>Three</li><li>Four</li></ul>"
    assert extract_text_from_html(html.encode()) == "One\nTwo\nThree\nFour"


def test_text_without_full_stops_still_overlaps_between_chunks():
    from app.documents import chunk_text

    captions = " ".join(f"word{index}" for index in range(600))  # like YouTube captions: no punctuation
    chunks = chunk_text(captions, chunk_size=1000, overlap=150)

    assert len(chunks) > 1 and all(len(chunk) <= 1000 for chunk in chunks)
    for first, second in zip(chunks, chunks[1:]):
        shared = second.split()[0]
        assert shared in first.split()[-30:]  # the next chunk starts inside the end of this one
