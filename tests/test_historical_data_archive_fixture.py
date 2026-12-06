"""Unavailable archival evidence may be skipped. Invalid supplied evidence must fail."""
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests import historical_data_archive_fixture as archives


class HistoricalDataArchiveFixtureTests(unittest.TestCase):
    def test_missing_folder_only_can_skip_and_restored_original_is_verified(self):
        name = 'autonomous-data-phase-u2i3soxk'
        raw = b'{"sample":"offline"}'
        digest = hashlib.sha256(raw).hexdigest()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with patch.object(archives, 'ROOT', root), patch.dict(
                    'os.environ', RESEARCHHELPER_HISTORICAL_ACCEPTANCE_ROOT=str(root/'supplied')):
                with self.assertRaises(FileNotFoundError):
                    archives.historical_folder('autonomous-data-phase-unrecognized')
                with self.assertRaisesRegex(unittest.SkipTest, name):
                    archives.historical_folder(name, digest)
                provided = root/'supplied'/name
                provided.mkdir(parents=True)
                with self.assertRaises(FileNotFoundError):
                    archives.historical_folder(name, digest)
                receipt = provided/'receipt.json'
                receipt.write_bytes(b'{}')
                with self.assertRaisesRegex(AssertionError, 'digest mismatch'):
                    archives.historical_folder(name, digest)
                receipt.write_bytes(raw)
                self.assertEqual(archives.historical_folder(name, digest), provided)
                local = root/'result/acceptance'/name
                local.parent.mkdir(parents=True)
                local.symlink_to(root/'missing-target')
                with self.assertRaisesRegex(AssertionError, 'Invalid historical archive directory'):
                    archives.historical_folder(name, digest)
