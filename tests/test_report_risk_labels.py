"""Saved risks and future conditions keep their roles in both report profiles."""
import copy
from pathlib import Path
import tempfile
import unittest
from lxml import html
from core.session import Session
from researchhelper.publication_content import (distinct_report_risks, reconcile_evidence_limits, reconcile_policy_prose,
                                                reconcile_treasury_curve_conditions, verified_observation_scopes)


class ReportRiskLabelTests(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory(prefix='report-role-control-')
        self.addCleanup(folder.cleanup)
        self.session=Session(Path(folder.name))
        self.addCleanup(self.session.agent.close_runtime)
        self.premise='经营周期与报表口径保持可比。'
        self.risk='结算周期变化可能影响比较。'
        self.followup='后续现金回收继续弱于盈利时重新核对。'
        self.invalidation='若渠道回款持续恶化则判断失效。'
        self.detail_note='过去一年估值数据缺失。'
        self.conditional_risk='若渠道需求持续回落且订单数据尚未取得，盈利下修压力会上升。'
        self.funding_risk='该项数据缺少可核对的依据，因此短期量能回升仍是待检验假设。'
        report=dict(title='条件与风险区分',conclusion='这是固定文字的呈现检查，不是证券判断。',
            logics=[dict(title='比较边界',argument=dict(claim='比较需要适用口径。',condition=self.premise),
                detail_analysis='应同时比较渠道回款与库存变化。'+self.invalidation,
                risk=self.risk,tracking=dict(indicator='现金流与利润方向',source='公司后续定期报告',
                    window='下次公开报告后',condition=self.followup))],
            risks=['缺少拆分时不确定具体原因。'+self.detail_note,
                   self.conditional_risk,self.funding_risk])
        self.task=self.session.create('说明利润与现金流比较的条件及风险。',research_mode='current')
        self.done=self.session.draft(self.task['id'],data_requests=[],report=report)
        self.saved=copy.deepcopy(self.session.agent.archive.report(self.task['id'],1))

    def document(self,profile):
        path=self.session.export(self.task['id'],profile=profile,format='html')
        return html.document_fromstring(path.read_text())

    def test_detailed_report_keeps_risk_at_the_end_without_relabeling_it(self):
        doc=self.document('detailed')
        risk=doc.get_element_by_id('risk')
        self.assertEqual(risk.text_content().count(self.risk),1)
        self.assertNotIn(self.risk,doc.get_element_by_id('logic-1').text_content())
        self.assertEqual(risk.xpath('following-sibling::*[not(self::footer)]'),[])
        self.assertNotIn('验证条件：'+self.risk,doc.find('.//main').text_content())
        self.assertEqual(self.session.agent.archive.report(self.task['id'],1),self.saved)

    def test_both_profiles_preserve_premise_and_risk_only_detail_shows_tracking(self):
        for profile in ('standard','detailed'):
            with self.subTest(profile=profile):
                doc=self.document(profile)
                logic=doc.xpath("//*[@id='logic-1']")[0]
                self.assertEqual(logic.text_content().count(self.premise),1)
                tracking=logic.xpath(".//*[contains(@class,'draft-tracking-rule')]")
                if profile == 'detailed':
                    self.assertIn(self.followup,tracking[0].text_content())
                else:
                    self.assertEqual(tracking,[])
                    self.assertNotIn(self.followup,doc.text_content())
                self.assertNotIn(self.risk,logic.text_content())
                self.assertIn(self.risk,doc.get_element_by_id('risk').text_content())
                self.assertIn(self.risk,doc.find('.//main').text_content())
        self.assertEqual(self.session.agent.archive.report(self.task['id'],1),self.saved)
        used=self.session.status(self.task['id'])['ledger']['used']
        self.assertEqual((used['model_calls'],used['data_requests']),(0,0))

    def test_both_editions_share_risks_even_when_the_condition_is_in_detailed_analysis(self):
        standard, detailed = (self.document(profile) for profile in ('standard', 'detailed'))
        lists = []
        for document in (standard, detailed):
            risk = document.get_element_by_id('risk')
            lists.append([item.text_content() for item in risk.xpath('./ul/li')])
            self.assertIn(self.conditional_risk,lists[-1])
            self.assertIn(self.funding_risk,lists[-1])
            self.assertNotIn(self.invalidation, document.get_element_by_id('logic-1').text_content())
            self.assertEqual(risk.text_content().count(self.invalidation), 1)
            self.assertEqual(risk.xpath('following-sibling::*[not(self::footer)]'), [])
        self.assertEqual(*lists)
        self.assertNotIn(self.detail_note, standard.find('.//main').text_content())
        risk = detailed.get_element_by_id('risk')
        self.assertNotIn(self.detail_note, risk.text_content())
        self.assertEqual(risk.xpath('./h2/a/@href'), ['#risk-source-notes'])
        self.assertIn(self.detail_note, detailed.get_element_by_id('risk-source-notes').text_content())


class EvidenceLimitTests(unittest.TestCase):
    def test_only_an_exact_original_backed_reading_retires_a_missing_status(self):
        for code, field, label, unit in (('603855.SH', 'profit', '净利润', '元'),
                ('510300.SH', 'unit_nav', '单位净值', '元'), ('CPI', 'value', '同比', '%')):
            with self.subTest(code=code):
                row = dict(id='D1', code=code, field=field, label=label, unit=unit, period='2026-09-30', value=1.23)
                stale = f'{code}2026-09-30{label}尚未取得'
                another_period = f'{code}2026-08-31{label}尚未核对'
                another_asset = f'OTHER2026-09-30{label}缺失'
                note = '同期读数为1.23' + unit
                value = f'{stale}，{note}；{another_period}。{another_asset}。同期变化仍不足以确定因果。'
                start = value.index('1.23')
                link = dict(start=start, end=start + len('1.23' + unit), original='1.23' + unit)
                scopes = verified_observation_scopes([row], {'D1'})
                rendered, links = reconcile_evidence_limits(value, [link], scopes)
                self.assertEqual(rendered, value.removeprefix(stale + '，'))
                self.assertEqual(rendered[links[0]['start']:links[0]['end']], link['original'])
                self.assertEqual(reconcile_evidence_limits(rendered, links, scopes), (rendered, links))
                for facts, refs in (([row], set()), ([dict(row, unit='原值')], {'D1'}),
                        ([row, dict(row, id='D2', series_basis='另一报表口径')], {'D1'})):
                    self.assertEqual(reconcile_evidence_limits(value, [link], verified_observation_scopes(facts, refs)),
                                     (value, [link]))

    def test_resolved_subject_keeps_unresolved_policy_and_antecedent(self):
        paragraph = '公告已披露，公告原文仍未取得。关于公告原文与事件影响的判断都缺少直接依据。若公告原文缺失，继续核对。'
        reading, _ = reconcile_evidence_limits(paragraph, [], {'公告原文'})
        self.assertEqual(reading, '公告已披露。关于事件影响的判断缺少直接依据。若公告原文缺失，继续核对。')

    def test_statement_replay_separates_research_cutoff_from_the_meeting_date(self):
        text = ('截至2026-11-29已取得材料，2025-12-10 FOMC声明正文未成功提取，目标利率区间及其较前次变化无法核对；'
                '本版也未取得会议前市场隐含政策路径，无法判断降息在多大程度上已被定价。')
        output, _ = reconcile_policy_prose(text, [], statement_dates=['2025-12-10'], easing=True)
        self.assertEqual(output, '会前市场对降息的定价程度仍有不确定性。')
        self.assertEqual(reconcile_policy_prose(text, [], statement_dates=['2025-10-29'], easing=True), (text, []))

    def test_confirmed_statement_retires_the_resolved_part_of_a_followup(self):
        resolved = '若声明确认的目标利率区间变化与当前无法核对的状态不同，或'
        remaining = '长端上行抵消短端下行，则复核曲线陡峭化判断。'
        later_meeting = '若2026-01-28的目标利率区间变化尚未核对，保留该条件。'
        value = resolved + remaining + later_meeting
        revised, _ = reconcile_policy_prose(value, [], statement_dates=['2025-12-10'])
        self.assertEqual(revised, '若' + remaining + later_meeting)

    def test_invalidation_deduplication_preserves_different_triggers(self):
        first = '若跌破18元且放量，则判断失效。'
        same = '如果跌破18元且放量则复核失效。'
        different_period = '若连续三日跌破18元且放量，则判断失效。'
        different_connector = '若跌破18元或放量，则判断失效。'
        self.assertEqual(distinct_report_risks([first, same, different_period], [different_connector]),
                         [first, different_period, different_connector])

    def test_curve_condition_reconciliation_preserves_risk_and_other_references(self):
        value = ('若长端因通胀预期上行更快导致曲线平坦化，或近期已观察的0.25%变动被充分计价，曲线观点会减弱。'
                 '若短端回落更快使期限利差走阔，曲线风险仍可独立判断。')
        start = value.index('0.25%')
        normalized, links = reconcile_treasury_curve_conditions(value,
            [dict(start=start, end=start + 5, original='0.25%')])
        self.assertIn('若10年期与2年期美债的收益率之差收窄', normalized)
        self.assertIn('若短端回落更快使期限利差走阔', normalized)
        self.assertIn('曲线观点会减弱', normalized)
        self.assertEqual(normalized[links[0]['start']:links[0]['end']], '0.25%')
        self.assertEqual(reconcile_treasury_curve_conditions(normalized, links), (normalized, links))


if __name__=='__main__':unittest.main()
