"""Independent tests for disclosed-data one-page historical reading editions."""
import copy
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import unicodedata
import unittest
from lxml import html

from researchhelper.report_examples import example_figures, render_example

ROOT = Path(__file__).resolve().parents[2]


class Words(HTMLParser):
    def __init__(self, source):
        super().__init__();self.words=[];self.feed(source)
    def handle_data(self, text):
        if text.strip():self.words.append(text)


class ReportExampleTests(unittest.TestCase):
    def setUp(self):
        self.catalog=json.loads((ROOT/'products/app/data/report_catalog.json').read_text())['sources']

    def test_all_six_readers_keep_figures_and_separate_original_inspection(self):
        for key in self.catalog:
            with self.subTest(key=key):
                reading=render_example(key,ROOT)
                tree=html.document_fromstring(reading)
                main=tree.find('.//main')
                self.assertIsNotNone(main)
                figures=main.xpath('.//*[contains(concat(" ",normalize-space(@class)," ")," example-chart ")]')
                expected = [figure for figure in example_figures(key,self.catalog[key])
                            if figure.get('presentation') != 'readings']
                self.assertEqual(len(figures),len(expected))
                self.assertTrue(all(node.get('role')=='img' and node.get('aria-label') for node in figures))
                self.assertIn('echarts.init',reading)
                self.assertIn('历史案例，非实时研究',main.text_content())
                self.assertFalse(main.xpath('.//aside|.//nav|.//details|.//summary'))
                self.assertEqual(len(tree.xpath('//*[@id="history-source"]')),1)
                self.assertTrue(main.xpath('.//a[@href="#history-source"]'))
                self.assertFalse(main.xpath('.//*[@id="report-inspector"]'))
                self.assertEqual(len(tree.xpath('//dialog[@id="report-inspector"]')),1)

    def test_ai_revenue_keeps_two_disclosed_estimates_beside_their_argument(self):
        tree = html.document_fromstring(render_example('semi', ROOT))
        figure, = tree.xpath('//main//*[@data-argument="0"]//figure[.//a[@href="#example-data-1"]]')
        self.assertEqual(figure.find('figcaption').text_content(), '2026E模型公司收入')
        self.assertEqual([paragraph.text_content() for paragraph in figure.findall('.//p')],
                         ['OpenAI30十亿美元', 'Anthropic9十亿美元'])
        self.assertFalse(figure.xpath('.//*[@role="img"]|.//table'))
        rows = tree.xpath('//*[@id="example-data-1"]//tbody/tr')
        self.assertEqual([[cell.text_content() for cell in row] for row in rows],
                         [['OpenAI', '30'], ['Anthropic', '9']])

    def test_directory_targets_are_unique_and_outside_customer_paper(self):
        for key, item in self.catalog.items():
            with self.subTest(key=key):
                tree=html.document_fromstring(render_example(key,ROOT))
                main=tree.find('.//main')
                directory=tree.xpath('//aside[@aria-label="报告目录"]/nav')
                self.assertEqual(len(directory),1)
                self.assertFalse(main.xpath('.//aside|.//nav'))
                targets=directory[0].xpath('./a/@href')
                self.assertEqual(targets,['#conclusion']+[
                    '#logic-'+str(index+1) for index in range(len(item['logics']))]+['#risk'])
                for target in targets:
                    self.assertEqual(len(main.xpath('.//*[@id=$ident]',ident=target[1:])),1)
                ids=tree.xpath('//@id')
                self.assertEqual(len(ids),len(set(ids)))
                self.assertIn('data-example-reader="single-page-3"',html.tostring(tree,encoding='unicode'))

    def test_complete_source_body_text_and_catalog_are_preserved(self):
        before=copy.deepcopy(self.catalog)
        normal=lambda text:re.sub(r'\s+','',unicodedata.normalize('NFKC',text))
        omitted_grids={'ipo':'超大IPO上市前后全A收益路径','consumer':'科技与消费归一化路径',
                       'broker':'特定机构各板块持仓与减持相对关系'}
        for key,item in self.catalog.items():
            source=(ROOT/'products/app/data'/item['source_html']).read_text()
            body=html.document_fromstring(source).find('.//main')
            reading=html.document_fromstring(render_example(key,ROOT))
            archive=reading.xpath('//*[contains(concat(" ",normalize-space(@class)," ")," archived-content ")]')
            self.assertEqual(len(archive),1)
            if key in omitted_grids:
                grids=body.xpath('.//*[contains(concat(" ",normalize-space(@class)," ")," chart-grid ")]')
                self.assertEqual(len(grids),1)
                self.assertIn(omitted_grids[key],grids[0].text_content())
                grids[0].drop_tree()
                self.assertIn('原件未披露的重绘数值不展示。',archive[0].text_content())
            text=normal(archive[0].text_content())
            for node in body.xpath('.//h1|.//h2|.//h3|.//p|.//li|.//th|.//td'):
                original=node.text_content()
                if key in omitted_grids:
                    original=original.replace('完整保留现有Demo已整理的研究内容。',
                        '保留公开研究正文与表格；旧整理稿的估画点位不作原件数据展示。')
                self.assertIn(normal(original),text,(key,node.tag,original[:100]))
            self.assertIn(normal(item['conclusion']),normal(reading.find('.//main').text_content()))
        self.assertEqual(before,self.catalog)

    def test_public_company_bindings_remain_in_both_case_editions(self):
        for key,item in self.catalog.items():
            original=html.document_fromstring((ROOT/'products/app/data'/item['source_html']).read_text())
            for number,logic in enumerate(item['logics'],1):
                paragraphs=[node.text_content() for node in original.xpath(
                    '//*[@id=$ident]/p[not(contains(@class,"source-note"))]',ident='reportLogic'+str(number))]
                self.assertEqual(paragraphs,logic['paragraphs'],(key,number))
        expected={'broker':['中信证券69%','华泰证券52%','广发证券41%'],
                  'medicine':['华宝恒生港股通创新药ETF','份额增加超过15亿份','不直接归入513120']}
        for key,statements in expected.items():
            with self.subTest(key=key):
                tree=html.document_fromstring(render_example(key,ROOT))
                main=tree.find('.//main').text_content()
                archive=tree.xpath('//*[contains(concat(" ",normalize-space(@class)," ")," archived-content ")]')[0].text_content()
                for statement in statements:
                    self.assertIn(statement,main)
                    self.assertIn(statement,archive)
                self.assertNotIn('光大',unicodedata.normalize('NFKC',main+archive))
                if key=='medicine':
                    cells=tree.xpath('//*[contains(concat(" ",normalize-space(@class)," ")," archived-content ")]//tr[td="华宝恒生港股通创新药ETF"]/td')
                    self.assertEqual([cell.text_content() for cell in cells],
                        ['华宝恒生港股通创新药ETF','份额增超15亿份','标的映射未核验，不归入513120'])

    def test_consumer_uses_disclosed_returns_not_reconstructed_price_path(self):
        figures=example_figures('consumer',self.catalog['consumer'])
        self.assertEqual(figures[0]['series'][0]['data'],[-28.1,10.9,13.7])
        self.assertNotIn('line',[figure.get('type') for figure in figures])

    def test_ipo_has_event_nodes_without_fictitious_return_coordinates(self):
        figure=example_figures('ipo',self.catalog['ipo'])[0]
        self.assertEqual(figure['kind'],'timeline')
        self.assertNotIn('series',figure)
        self.assertEqual(figure['nodes'][-1]['name'],'预计上市')

    def test_broker_excludes_arbitrary_bubble_coordinates(self):
        figures=example_figures('broker',self.catalog['broker'])
        self.assertEqual(len(figures),1)
        self.assertEqual(figures[0]['series'][0]['data'][0],-17.13)
        self.assertNotIn('bubble',[figure.get('type') for figure in figures])

    def test_missing_values_and_lower_bound_annotation_remain_explicit(self):
        self.assertIsNone(example_figures('medicine',self.catalog['medicine'])[0]['series'][0]['data'][-1])
        self.assertEqual(example_figures('semi',self.catalog['semi'])[0]['series'][1]['labels'][-1],'87+')

    def test_original_reports_are_never_written(self):
        paths=[ROOT/'products/app/data'/item['source_html'] for item in self.catalog.values()]
        before={path:hashlib.sha256(path.read_bytes()).hexdigest() for path in paths}
        for key in self.catalog:render_example(key,ROOT)
        self.assertEqual(before,{path:hashlib.sha256(path.read_bytes()).hexdigest() for path in paths})

    def test_unknown_example_is_rejected(self):
        with self.assertRaises(ValueError):render_example('../secret',ROOT)


if __name__=='__main__':unittest.main()
