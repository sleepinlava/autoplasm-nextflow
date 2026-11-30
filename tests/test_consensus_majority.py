"""Strict majority: four-tool truth table and weight independence."""
import csv
import itertools
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'bin/plasmid_consensus.R'
TOOLS = ('genomad', 'platon', 'plasme', 'plasx')


class MajorityTests(unittest.TestCase):
    def run_calls(self, patterns, active=TOOLS, options=(), error=None):
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory)
            (p/'input.fa').write_text(''.join(f'>c{i}\nACGT\n' for i in range(len(patterns))))
            (p/'genomad.tsv').write_text('seq_name\tplasmid_score\n' + ''.join(
                f'c{i}\t0.9\n' for i, pattern in enumerate(patterns) if pattern[0]))
            args = ['Rscript', str(SCRIPT), '--assembly', str(p/'input.fa'),
                    '--genomad-summary', str(p/'genomad.tsv'), '--method', 'majority_vote',
                    '--include-all-contigs', 'true', '--out-fasta', str(p/'out.fa'),
                    '--out-predictions', str(p/'pred.tsv'), '--out-consensus', str(p/'cons.tsv')]
            for j, tool in enumerate(TOOLS[1:], 1):
                if tool not in active:
                    continue
                extra = p/f'S.{tool}.tsv'
                if tool == 'plasx':
                    extra.write_text('contig\tscore\n' + ''.join(
                        f'c{i}\t{0.9 if pattern[j] else 0.1}\n' for i, pattern in enumerate(patterns)))
                else:
                    extra.write_text('contig_id\tclassification\n' + ''.join(
                        f'c{i}\t{"plasmid" if pattern[j] else "chromosome"}\n'
                        for i, pattern in enumerate(patterns)))
                args += ['--extra', str(extra)]
            run = subprocess.run(args + list(options), capture_output=True, text=True)
            if error:
                self.assertNotEqual(run.returncode, 0)
                self.assertIn(error, run.stderr)
                self.assertFalse((p/'cons.tsv').exists())
                return
            self.assertEqual(run.returncode, 0, run.stderr)
            with (p/'cons.tsv').open() as f:
                rows = {r['contig_id']: r['plasmid_call'] for r in csv.DictReader(f, delimiter='\t')}
            return [rows[f'c{i}'] == 'plasmid' for i in range(len(patterns))]

    def test_all_sixteen_combinations(self):
        patterns = list(itertools.product((False, True), repeat=4))
        self.assertEqual(self.run_calls(patterns), [sum(votes) >= 3 for votes in patterns])

    def test_other_three_override_genomad_and_tie_fails(self):
        patterns = [(0,1,1,1), (1,0,0,0), (1,1,0,0), (1,1,0,1)]
        self.assertEqual(self.run_calls(patterns), [True,False,False,True])

    def test_weights_do_not_change_majority(self):
        patterns = [(0,1,1,1), (1,0,0,0), (1,1,0,0)]
        self.assertEqual(self.run_calls(patterns, options=('--weights','genomad:0.99,platon:0.003,plasme:0.003,plasx:0.004')), [True,False,False])

    def test_three_active_tools_need_two_positive_votes(self):
        patterns = [(0,1,1,0), (1,0,0,0)]
        self.assertEqual(self.run_calls(patterns, active=('genomad','platon','plasme')), [True,False])

    def test_expected_tools_pin_denominator_when_output_missing(self):
        # All four tools configured; plasx output never arrives. The missing
        # tool stays in the denominator (4), so three remaining tools must
        # agree and genomad plus one other is not enough.
        patterns = [(1,1,1,0), (1,1,0,0), (0,1,1,1)]
        self.assertEqual(
            self.run_calls(patterns, active=('genomad','platon','plasme'),
                           options=('--expected-tools','genomad,platon,plasme,plasx')),
            [True,False,False])

    def test_expected_tools_prevent_single_tool_demotion(self):
        # Only geNomad output present but all four configured: no silent
        # demotion to single_tool, geNomad alone cannot select.
        patterns = [(1,0,0,0)]
        self.assertEqual(
            self.run_calls(patterns, active=('genomad',),
                           options=('--expected-tools','genomad,platon,plasme,plasx')),
            [False])

    def test_expected_tools_rejects_unknown_tool(self):
        self.run_calls([(1,0,0,0)], options=('--expected-tools','genomad,bogus'),
                       error="--expected-tools: unknown tool")

    def test_expected_tools_requires_genomad(self):
        self.run_calls([(1,0,0,0)], options=('--expected-tools','platon,plasme'),
                       error="genomad is mandatory")

if __name__ == '__main__':
    unittest.main()
