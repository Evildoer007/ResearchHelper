"""Replay the current parser on the CATL interim filing pinned in the presentation fixture.

The separate historical default-App run had fourteen checks and is not rerun
by this regression. Here the current parser must reproduce the retained filing's
plain pages and confirm financial table geometry against the original bytes.
"""
import copy
import importlib

from researchhelper.contracts import ContractError
from researchhelper.evidence import extract_material
from researchhelper.material_parser import verified_material
from researchhelper.pdf_material import EXTRACT_VERSION

prior = importlib.import_module('tests.test_pdf_physical_rules')


class CurrentPhysicalRuleRegressionTests(prior.PdfPhysicalRuleTests):
    parser_version = EXTRACT_VERSION

    def test_new_parser_preserves_every_plain_page_and_original_byte_hash(self):
        self.assertEqual(self.material['extract_version'], EXTRACT_VERSION)
        self.assertEqual(self.material['hash'], self.old['hash'])
        self.assertEqual([part for part in self.material['parts'] if 'pdf_table' not in part],
                         [part for part in self.old['parts'] if 'pdf_table' not in part])

    def test_mutated_geometry_cannot_reproduce_original_bytes(self):
        changed = copy.deepcopy(self.material)
        table = next(part for part in changed['parts'] if 'pdf_table' in part)
        table['pdf_table']['column_bounds'][0] += 10
        with self.assertRaisesRegex(ContractError, '留存正文与原件提取版本不一致'):
            verified_material(changed, self.payload)

    def test_unregistered_parser_version_is_rejected(self):
        with self.assertRaises(ContractError):
            extract_material(self.old['name'], self.payload, extract_version='pdf-unknown')
