"""Exercise parsing, persistence, download and web-import boundaries in a disposable library."""
from io import BytesIO
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from flask import Flask
from retrieval.uploads import ImportError, clean_text, extract, page_list, public_target, register_uploads, slide_texts
from retrieval.vision import ImageJobs


class UploadTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.app = app = Flask(__name__)
        app.testing = True
        register_uploads(app, self.directory.name)
        self.client = app.test_client()

    def tearDown(self):
        self.assertTrue(self.app.extensions['upload_images'].wait_idle(10))
        self.directory.cleanup()

    def test_file_roundtrip_and_download(self):
        text = '# 教学资料\n等式两边同加同减。'
        response = self.client.post('/api/uploads', data={'file': (BytesIO(text.encode()), '资料.md')})
        self.assertEqual(response.status_code, 201)
        item = response.json['upload']
        self.assertEqual(item['title'], '资料')
        self.assertEqual(self.client.get('/api/uploads/' + item['id']).json['upload']['content'], text)
        self.assertEqual(self.client.get('/api/uploads/' + item['id'] + '/download').data, text.encode())
        self.assertEqual(len(self.client.get('/api/uploads').json['uploads']), 1)
        self.assertNotIn('raw', self.client.get('/api/uploads').json['uploads'][0])

    def test_invalid_files_do_not_persist(self):
        for raw, name in [(b'', 'empty.txt'), (b'<script>x</script>', 'bad.exe'), (b'broken', 'bad.docx')]:
            response = self.client.post('/api/uploads', data={'file': (BytesIO(raw), name)})
            self.assertEqual(response.status_code, 400)
        self.assertEqual(self.client.get('/api/uploads').json['uploads'], [])

    def test_docx_paragraph_and_table(self):
        from docx import Document
        doc = Document(); doc.add_paragraph('知识点讲解')
        doc.add_table(rows=1, cols=1).cell(0, 0).text = '表格中的内容'
        buffer = BytesIO(); doc.save(buffer)
        content = extract(buffer.getvalue(), 'test.docx')
        self.assertIn('知识点讲解', content)
        self.assertIn('表格中的内容', content)

    def test_docx_preserves_interleaved_questions_and_answer_tables(self):
        from docx import Document
        doc = Document()
        doc.add_paragraph('第1题：计算 2+3。')
        doc.add_table(rows=1, cols=1).cell(0, 0).text = '第1题学生作答：6'
        doc.add_paragraph('第2题：计算 4+5。')
        doc.add_table(rows=1, cols=1).cell(0, 0).text = '第2题学生作答：9'
        buffer = BytesIO(); doc.save(buffer)
        self.assertEqual(extract(buffer.getvalue(), 'paper.docx').splitlines(), [
            '第1题：计算 2+3。', '第1题学生作答：6',
            '第2题：计算 4+5。', '第2题学生作答：9'])

    def test_pdf_text_drops_controls_and_restores_founder_letters(self):
        # 方正 fonts: 狓 is x, 犃 is A; U+E011 is the figure dash, U+E5C5 an arrow shaft.
        self.assertEqual(clean_text('如果｜狓｜＝２\x00，点犃\x01\r\n图１1', pdf=True),
                         '如果｜x｜＝２，点A\n图１-1')
        # Outside PDF text the rare characters stay; controls still go.
        self.assertEqual(clean_text('狓\x00\x0b表\t格'), '狓表\t格')

    def test_pdf_with_unmapped_glyphs_imports(self):
        class Page:
            def extract_text(self):
                return '第一章 有理数\n点犃\x00 与点犅\x00 的距离'
        reader = type('Reader', (), {'is_encrypted': False, 'pages': [Page()]})()
        with patch('pypdf.PdfReader', return_value=reader), patch('retrieval.uploads.prepare_images', return_value=[]):
            response = self.client.post('/api/uploads', data={'file': (BytesIO(b'%PDF-1.7'), '教材.pdf')})
            self.assertTrue(self.app.extensions['upload_images'].wait_idle(10))
        self.assertEqual(response.status_code, 201, response.json)
        content = self.client.get('/api/uploads/' + response.json['upload']['id']).json['upload']['content']
        self.assertEqual(content, '第一章 有理数\n点A 与点B 的距离')

    def test_pdf_glyph_numbers_are_dropped_and_their_pages_named(self):
        # A font with no character map: pypdf gives /cid036/cid073… for "Chapter", pdfminer (cid:36).
        garbled = '/cid036/cid073/cid066/cid081/cid085/cid070/cid083/cid001/cid63156/cid027'
        texts = ['Chapter 3\nTransport Layer', garbled + '\nwhen connection begins,\nincrease rate exponentially',
                 'TCP slow start (cid:12)', garbled + '\n' + garbled.replace('/cid0', '/cid1')]
        pages = [type('Page', (), {'extract_text': lambda self, text=text: text})() for text in texts]
        reader = type('Reader', (), {'is_encrypted': False, 'pages': pages})()
        with patch('pypdf.PdfReader', return_value=reader), patch('retrieval.uploads.prepare_images', return_value=[]):
            warnings = []
            self.assertEqual(extract(b'%PDF-1.7', '课件.pdf', warnings).split('\n'),
                             ['Chapter 3', 'Transport Layer', 'when connection begins,', 'increase rate exponentially',
                              'TCP slow start', ''])
            self.assertEqual(len(warnings), 1)
            self.assertTrue(warnings[0].startswith('第 2、4 页（共 2/4 页）的文字在 PDF 里是没有字符对照的字体编码'))
            response = self.client.post('/api/uploads', data={'file': (BytesIO(b'%PDF-1.7'), '课件.pdf')})
            self.assertTrue(self.app.extensions['upload_images'].wait_idle(10))
        self.assertEqual(response.status_code, 201, response.json)
        self.assertIn(warnings[0], response.json['upload']['warnings'])
        listed = self.client.get('/api/uploads').json['uploads'][0]
        self.assertIn(warnings[0], listed['warnings'])
        self.assertEqual((page_list([2, 3, 4, 7, 9, 10]), page_list(list(range(1, 40, 2)), shown=3)), ('2—4、7、9—10', '1、3、5等'))

    def test_long_pdf_is_accepted(self):
        class Page:
            def extract_text(self):
                return '正文'
        reader = type('Reader', (), {'is_encrypted': False, 'pages': [Page()] * 450})()
        with patch('pypdf.PdfReader', return_value=reader), patch('retrieval.uploads.prepare_images', return_value=[]):
            response = self.client.post('/api/uploads', data={'file': (BytesIO(b'%PDF-1.7'), '教材.pdf')})
            self.assertEqual(response.status_code, 201, response.json)
            self.assertTrue(self.app.extensions['upload_images'].wait_idle(10))

    def test_pptx_slides_give_text_tables_groups_and_notes_and_pictures_come_later(self):
        from PIL import Image
        from pptx import Presentation
        from pptx.util import Inches
        deck = Presentation()
        first = deck.slides.add_slide(deck.slide_layouts[1])
        first.shapes.title.text = '运输层服务'
        first.placeholders[1].text_frame.text = '逻辑通信'
        first.placeholders[1].text_frame.paragraphs[0].add_line_break()
        first.placeholders[1].text_frame.paragraphs[0].add_run().text = '进程之间'
        first.notes_slide.notes_text_frame.text = '先问学生：\n网络层和运输层有什么不同？'
        second = deck.slides.add_slide(deck.slide_layouts[5])
        second.shapes.title.text = 'UDP 报文段'
        table = second.shapes.add_table(2, 2, Inches(1), Inches(2), Inches(4), Inches(1)).table
        for (row, col), text in {(0, 0): '字段', (0, 1): '长度', (1, 0): '源端口', (1, 1): '16 位'}.items():
            table.cell(row, col).text = text
        group = second.shapes.add_group_shape()
        group.shapes.add_textbox(Inches(1), Inches(4), Inches(2), Inches(1)).text_frame.text = '检验和'
        picture = BytesIO()
        Image.new('RGB', (40, 30), 'green').save(picture, format='PNG')
        picture.seek(0)
        second.shapes.add_picture(picture, Inches(6), Inches(2))
        raw = BytesIO()
        deck.save(raw)
        self.assertEqual(slide_texts(raw.getvalue()), [
            '运输层服务\n逻辑通信\n进程之间\n备注：先问学生： 网络层和运输层有什么不同？',
            'UDP 报文段\n字段 | 长度\n源端口 | 16 位\n检验和'])
        self.assertIn('另存为 PPTX', self.client.post('/api/uploads', data={'file': (BytesIO(b'old'), '课件.ppt')}).json['error'])
        response = self.client.post('/api/uploads', data={'file': (BytesIO(raw.getvalue()), '第三章.pptx')})
        self.assertEqual(response.status_code, 201, response.json)
        item = response.json['upload']
        self.assertEqual((item['title'], item['image_status']), ('第三章', 'pending'))
        self.assertTrue(self.app.extensions['upload_images'].wait_idle(10))
        images = self.client.get('/api/uploads/' + item['id'] + '/images').json
        self.assertEqual(([i['page_no'] for i in images['images']], images['pending']), ([2], False))
        self.assertEqual(self.client.get('/api/uploads').json['uploads'][0]['image_status'], 'done')
        # An upload deleted while its pictures are being read gets none stored.
        jobs = ImageJobs(self.directory.name)
        jobs.run('missing')

    def test_binary_text_file_is_named_as_such(self):
        response = self.client.post('/api/uploads', data={'file': (BytesIO('Lesson 1 教案'.encode('utf-16-le')), '教案.txt')})
        self.assertEqual(response.status_code, 400)
        self.assertIn('二进制', response.json['error'])
        self.assertNotIn('扫描版', response.json['error'])

    def test_url_import_extracts_text_without_script(self):
        body = '<title>课程文章</title><p>等式性质</p><script>danger()</script><p>课堂例题</p>'.encode()
        with patch('retrieval.uploads.fetch_public', return_value=(body, 'text/html', 'utf-8', 'https://example.com/lesson')):
            response = self.client.post('/api/uploads', json={'url': 'https://example.com/lesson'})
        self.assertEqual(response.status_code, 201)
        item = response.json['upload']
        self.assertEqual(item['title'], '课程文章')
        content = self.client.get('/api/uploads/' + item['id']).json['upload']['content']
        self.assertIn('等式性质', content)
        self.assertNotIn('danger', content)

    def test_nonpublic_or_credential_url_rejected(self):
        for url in ['file:///secret', 'https://user:pass@example.com', 'http://example.com:9000']:
            with self.assertRaises(ImportError): public_target(url)
        with patch('retrieval.uploads.socket.getaddrinfo', return_value=[(2, 1, 6, '', ('127.0.0.1', 80))]):
            with self.assertRaises(ImportError): public_target('http://localhost')
        self.assertEqual(self.client.post('/api/uploads', json=[]).status_code, 400)
        self.assertEqual(self.client.get('/api/uploads/missing').status_code, 404)


if __name__ == '__main__':
    unittest.main()
