"""The web preview is read back from the downloaded file: every text of every page is in its SVG, model text is
escaped, and a master's pictures are linked to the template route instead of copied into every page."""
import re
import unittest
from xml.etree import ElementTree as ET

from test_lesson_design import CONTEXT, with_notes   # first: it puts server/ on the import path
from test_profiles import module
from lecture import design as D
from pptx import Presentation
from io import BytesIO
from slides import lesson_layout as L, lesson_slides as LS
from slides.ppt_templates import available_templates, template_record
from slides.pptkit_export import build_lesson_pptx
from slides.slide_svg import deck_svgs

SVG = '{http://www.w3.org/2000/svg}'


def built(template, change=None):
    raw = with_notes()
    if change:
        change(raw)
    design = D.validate(raw, CONTEXT)[0]
    deck = LS.plan(design, label=design['title'], lines=['大学 · 概率论'], frame=L.frame_for(template_record(template)))
    return build_lesson_pptx(deck, template)


def flat(text):
    return re.sub(r'[\s ⁠]+', '', text)


class PreviewFromTheFile(unittest.TestCase):
    def test_every_text_of_every_page_is_drawn_on_every_template(self):
        for template in [item['id'] for item in available_templates() if item['semantic']]:
            data = built(template)
            pages = deck_svgs(data, lambda name: f'/media/{name}')
            prs = Presentation(BytesIO(data))
            self.assertEqual(len(pages), len(prs.slides))
            for number, (svg, slide) in enumerate(zip(pages, prs.slides), 1):
                root = ET.fromstring(svg)
                drawn = flat(''.join(root.itertext()))
                for shape in slide.shapes:
                    if shape.has_text_frame and flat(shape.text_frame.text):
                        self.assertIn(flat(shape.text_frame.text), drawn, (template, number, shape.name))
                # No picture of the master is copied into a page.
                links = [node.get('href') for node in root.iter(SVG + 'image')]
                self.assertFalse([link for link in links if link.startswith('data:') and len(link) > 60000], template)

    def test_model_text_is_escaped(self):
        def inject(raw):
            raw['items'][0]['stem'] = '<script>alert(1)</script> & "引号" ' + raw['items'][0]['stem']
        pages = deck_svgs(built('teaching-blue', inject))
        markup = ''.join(pages)
        self.assertNotIn('<script', markup)
        self.assertIn('&lt;script&gt;', markup)
        for svg in pages:
            ET.fromstring(svg)

    def test_master_pictures_are_served_by_the_template_route(self):
        client = module.app.test_client()
        pages = deck_svgs(built('notebook'), lambda name: f'/api/presentation-templates/notebook/media/{name}')
        links = sorted({link for svg in pages for link in re.findall(r'href="(/api/presentation-templates/[^"]+)"', svg)})
        self.assertTrue(links)
        for link in links:
            response = client.get(link)
            self.assertEqual(response.status_code, 200, link)
            self.assertTrue(response.mimetype.startswith('image/'))
        for bad in ('../presentation.xml', 'image1.xml', 'missing.png'):
            self.assertEqual(client.get(f'/api/presentation-templates/notebook/media/{bad}').status_code, 404, bad)
        self.assertEqual(client.get('/api/presentation-templates/teaching-blue/media/image1.png').status_code, 404)
