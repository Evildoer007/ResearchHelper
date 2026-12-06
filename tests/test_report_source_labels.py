"""Concrete source names remain presentation, never an evidence approval."""
from copy import deepcopy
import gzip,json,socket,unittest
from unittest.mock import patch
from lxml import html
from tests import ROOT
from researchhelper.contracts import canonical,fingerprint
from researchhelper.publication_content import source_label,publication_source_labels,publication_dataset,project_content
from researchhelper.report_designer import design

FIXTURE=ROOT/'tests/fixtures/report-compaction.json.gz'


def seal(record):
    record['request_hash']=fingerprint(dict(source=record['source'],operation=record['operation'],parameters=record['parameters']))
    record['snapshot_hash' if record['kind']=='material' else 'hash']=fingerprint(record['snapshot'])
    return record


def release_fixture(channel,url):
    entry=dict(id='entry',title='Synthetic channel-label fixture',url=url,published_at=None)
    parent=seal(dict(id='catalog',source='official',kind='api',task_id='fixture',research_version=1,
        operation='release_catalog',parameters=dict(channel=channel,page='0'),snapshot=dict(entries=[entry])))
    child=seal(dict(id='original',source='official',kind='material',task_id='fixture',research_version=1,
        operation='release_original',parameters=dict(catalog_id='catalog',release_id='entry'),snapshot=dict(official_origin=deepcopy(entry))))
    return dict(task_id='fixture',research_version=1,source_records=[parent,child])


class ReportSourceLabelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.content=json.loads(gzip.decompress(FIXTURE.read_bytes()))
    def setUp(self):
        self.guard=patch.object(socket.socket,'connect',side_effect=AssertionError('No external request'))
        self.guard.start();self.addCleanup(self.guard.stop)
    def test_string_api_and_unknown_records_keep_the_generic_fallback(self):
        for value,want in [('official','公开来源'),('ifind','iFinD'),('tinyshare','Tinyshare'),('wind','Wind'),('other','other'),(None,'')]:
            with self.subTest(value=value):self.assertEqual(source_label(value),want)
        self.assertEqual(source_label(dict(source='official',operation='unknown')),'公开来源')
    def test_real_retained_exchange_and_index_channels_are_named(self):
        self.assertEqual(publication_source_labels(self.content),{'saved-etf_pcf':'上交所ETF申赎清单','saved-index_file':'中证指数成分权重'})
    def test_public_channel_names_do_not_relabel_a_data_vendor(self):
        record=deepcopy(self.content['source_records'][0])
        for source,label in [('ifind','iFinD'),('tinyshare','Tinyshare'),('wind','Wind')]:
            record['source']=source;seal(record)
            self.assertEqual(source_label(record),label)
    def test_missing_or_conflicting_exchange_identity_uses_a_generic_name(self):
        source=deepcopy(self.content['source_records'][0])
        for edit in [lambda r:r['snapshot']['exchange_origin'].pop('url'),
                     lambda r:r['snapshot']['exchange_origin'].update(url='https://query.sse.com.cn.invalid/'),
                     lambda r:r['snapshot']['data'][0].update(ts_code='159919.SZ'),
                     lambda r:r['parameters'].update(ts_code='159919.SZ')]:
            record=deepcopy(source);edit(record);seal(record)
            self.assertEqual(source_label(record),'公开来源')
    def test_changed_hashes_do_not_get_a_precise_name(self):
        for name in ('hash','request_hash'):
            record=deepcopy(self.content['source_records'][0]);record[name]='changed'
            self.assertEqual(source_label(record),'公开来源')
    def test_index_role_identity_and_url_must_describe_the_same_channel(self):
        source=deepcopy(self.content['source_records'][1])
        for edit in [lambda r:r['snapshot'].update(index_code='unregistered'),
                     lambda r:r['snapshot']['parsed'].update(role='members'),
                     lambda r:r['snapshot']['parsed'].update(index_code='000905.SH'),
                     lambda r:r['snapshot'].update(url='https://oss-ch.csindex.com.cn.invalid/000300closeweight.xls')]:
            record=deepcopy(source);edit(record);seal(record)
            self.assertEqual(source_label(record),'公开来源')
        source['snapshot']['role']=source['snapshot']['parsed']['role']='members';seal(source)
        self.assertEqual(source_label(source),'中证指数成分名单')
    def test_index_directory_uses_its_registered_endpoint(self):
        from researchhelper.index_sources import csi_catalogue_url
        record=seal(dict(id='catalog',source='official',kind='api',task_id='fixture',research_version=1,
            operation='index_catalog',parameters=dict(index_code='000300.SH'),
            snapshot=dict(index_code='000300.SH',role='catalog',url=csi_catalogue_url('000300.SH'))))
        self.assertEqual(source_label(record),'中证指数文件目录')
        record['snapshot']['url']+='&other=1';seal(record)
        self.assertEqual(source_label(record),'公开来源')
    def test_registered_official_documents_inherit_their_bound_directory_channel(self):
        channels=[('nbs_release','https://www.stats.gov.cn/sj/zxfbhjd/202609/t20260930_1965449.html','国家统计局'),
            ('fed_fomc','https://www.federalreserve.gov/newsevents/pressreleases/monetary20261028a.htm','美联储'),
            ('pbc_news','https://www.pbc.gov.cn/goutongjiaoliu/113456/113469/2026110412345678/index.html','中国人民银行'),
            ('mof_news','https://www.mof.gov.cn/zhengwuxinxi/caizhengxinwen/202611/t20261104_4000012.htm','财政部'),
            ('cninfo','https://static.cninfo.com.cn/finalpage/2026-11-04/1234567890.PDF','巨潮资讯'),
            ('hkex','https://www1.hkexnews.hk/listedco/listconews/sehk/2026/1104/2026110400123.pdf','披露易')]
        for channel,url,label in channels:
            with self.subTest(channel=channel):
                self.assertEqual(publication_source_labels(release_fixture(channel,url)),dict(catalog=label,original=label))

    def test_attachment_and_directory_share_the_same_version_source_projection(self):
        content=release_fixture('nbs_release','https://www.stats.gov.cn/sj/zxfbhjd/202609/t20260930_1965449.html')
        original=content['source_records'].pop()
        content['materials']=[original]
        self.assertEqual(publication_source_labels(content),dict(catalog='国家统计局',original='国家统计局'))
        original['research_version']=2
        self.assertEqual(publication_source_labels(content),dict(catalog='国家统计局'))
    def test_retained_statistical_originals_keep_their_actual_channel(self):
        task=json.loads((ROOT/'result/acceptance/one-sentence-research-m4v02ejg/task.json').read_text())
        originals=[r for r in task['source_records'] if r.get('operation')=='release_original']
        labels=publication_source_labels(task)
        self.assertEqual(len(originals),2)
        self.assertTrue(all(labels[r['id']]=='国家统计局' for r in originals))
    def test_missing_foreign_changed_or_duplicate_parent_keeps_the_original_generic(self):
        original=release_fixture('nbs_release','https://www.stats.gov.cn/sj/zxfbhjd/202609/t20260930_1965449.html')
        for change in ('missing','foreign','version','duplicate','hash','entry','channel'):
            content=deepcopy(original);parent,child=content['source_records']
            if change=='missing':content['source_records'].remove(parent)
            elif change=='foreign':parent['task_id']='other'
            elif change=='version':parent['research_version']=2
            elif change=='duplicate':content['source_records'].append(deepcopy(parent))
            elif change=='hash':parent['hash']='changed'
            elif change=='entry':child['snapshot']['official_origin']['title']='changed';seal(child)
            elif change=='channel':parent['parameters']['channel']='fed_fomc';seal(parent)
            with self.subTest(change=change):self.assertEqual(publication_source_labels(content)['original'],'公开来源')
    def test_lookalike_or_unregistered_original_is_not_given_the_registered_name(self):
        for channel,url in [('nbs_release','https://www.stats.gov.cn.invalid/sj/zxfbhjd/202609/t20260930_1965449.html'),
                            ('unknown','https://www.stats.gov.cn/sj/zxfbhjd/202609/t20260930_1965449.html')]:
            content=release_fixture(channel,url)
            self.assertEqual(publication_source_labels(content)['original'],'公开来源')
    def test_foreign_source_cannot_replace_this_reports_channel_name(self):
        content=deepcopy(self.content);source=content['source_records'][0]
        for field,value in [('task_id','other'),('research_version',2)]:
            foreign=deepcopy(content);foreign['source_records'][0][field]=value
            self.assertNotIn(source['id'],publication_source_labels(foreign))
            self.assertEqual(publication_dataset(foreign)['rows'][0][-1],'公开来源')
    def test_reports_inspectors_internal_basis_and_exports_share_names_without_changing_values(self):
        content=deepcopy(self.content);before=canonical(content)
        expected=[['510300.SH','单位净值','2026-10-21','4.1856','元','上交所ETF申赎清单']]
        data=publication_dataset(content)
        self.assertEqual(data['rows'][0],expected[0]);self.assertEqual(len(data['rows']),301)
        self.assertTrue(all(row[-1]=='中证指数成分权重' for row in data['rows'][1:]))
        for row,fact in zip(data['rows'],content['draft']['facts']):
            self.assertEqual(row[:5],[fact['code'],fact['label'],fact['period'],fact['raw_value'],fact['unit']])
        internal=project_content(content,'detailed')['logic_blocks']['logic-2']
        self.assertTrue(any(row.get('text')=='中证指数成分权重' for row in internal))
        for profile in ('standard','detailed'):
            with self.subTest(profile=profile):
                result=design(content,ROOT,profile=profile);tree=html.document_fromstring(result['html'])
                self.assertIn('上交所ETF申赎清单',tree.find('.//main').text_content())
                self.assertIn('中证指数成分权重',tree.find('.//main').text_content())
                self.assertNotIn('公开来源',tree.find('.//main').text_content())
                self.assertIn('上交所ETF申赎清单',tree.get_element_by_id('draft-basis-1').text_content())
                self.assertEqual(result['document']['dataset'],data)
        self.assertEqual(canonical(content),before)
    def test_unused_acquisition_does_not_appear_as_a_report_source(self):
        content=deepcopy(self.content)
        unused=release_fixture('fed_fomc','https://www.federalreserve.gov/newsevents/pressreleases/monetary20261028a.htm')['source_records'][0]
        unused.update(id='unused',task_id=content['task_id'],research_version=content['research_version'])
        content['source_records'].append(unused);content.pop('content_hash',None);content['content_hash']=fingerprint(content)
        for profile in ('standard','detailed'):
            tree=html.document_fromstring(design(content,ROOT,profile=profile)['html'])
            self.assertNotIn('美联储',tree.find('.//main').text_content())
            self.assertEqual(len(content['source_records']),3)

    def test_incomplete_metadata_keeps_usable_data_and_both_reports(self):
        content=deepcopy(self.content);content['source_records'][0]['snapshot']['exchange_origin'].pop('url')
        seal(content['source_records'][0]);content.pop('content_hash',None);content['content_hash']=fingerprint(content)
        for profile in ('standard','detailed'):
            result=design(content,ROOT,profile=profile)
            self.assertEqual(len(result['document']['dataset']['rows']),301)
            self.assertEqual(result['document']['dataset']['rows'][0][-1],'公开来源')
            self.assertIn('策略逻辑',result['html'])

if __name__=='__main__':unittest.main()
