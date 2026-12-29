# Supervised local engineering workflow

The local recipe connects a bounded set of file changes and validation commands
to the existing terminal assignment lifecycle. The recipe is supplied by the
lead or operator. It does not generate a cloud plan or claim a specialist model
has been qualified. Local terminal execution is selected explicitly.

Create a JSON recipe inside the workspace, with this shape

```json
{
  "goal": "Implement and test addition",
  "changes": [
    {"type": "write", "path": "demo/addition.py", "expected_sha256": null,
     "content": "def add(a, b):\n    return a + b\n"},
    {"type": "write", "path": "demo/test_addition.py", "expected_sha256": null,
     "content": "import unittest\nfrom addition import add\nclass TestAdd(unittest.TestCase):\n    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n"}
  ],
  "validations": [
    {"type": "run", "argv": ["python", "-m", "unittest", "discover", "-s", "demo"], "timeout": 30}
  ]
}
```

Submit with `py scripts/swarm.py engineering submit recipe.json`. The returned
ID is awaiting approval. The owner reviews and approves the exact assignment in
their interactive terminal using `py scripts/swarm.py approve ID`. Then run
`py scripts/swarm.py execute ID` and inspect the recorded results. The lead
reviews them with `py scripts/swarm.py review ID accept "Evidence inspected"`
or requests correction with `correct` and a note. Obtain the final report with
`py scripts/swarm.py engineering report ID`.
The report includes the linked attempt history in chronological order.

For a failed or interrupted assignment, inspect partial effects first. Submit a
new recipe with current file hashes using `engineering submit recipe.json
--after ID`. The successor requires its own approval. No action is automatically
replayed. A report is verified only after successful recorded actions, a
nonempty passing test result, acceptance and matching current file evidence.
Unsupported, truncated or skipped test summaries remain unverified.

The integration test uses a disposable workspace, simulated owner input and a
real Python test subprocess. It reads the report from a fresh process and also
exercises a failed task followed by a separately submitted correction. This
establishes the local workflow only. It does not verify a live cloud provider.
