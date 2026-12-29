"""Versioned, static Python qualification cases. Model text is never executed."""
import ast
import hashlib
import json
from . import python_holdout

# Each row is a distinct category with two independent questions.
GROUPS = (
    ("syntax", "basic", ("Return a Python empty tuple expression.", "()", "expr"),
     ("Return a Python one-element tuple expression containing x.", "(x,)", "expr")),
    ("variables", "basic", ("Return an expression assigning no values that adds 1 to count.", "count+1", "expr"),
     ("Return an expression swapping a and b as a tuple in reverse order.", "b,a", "expr")),
    ("conditions", "intermediate", ("Return an expression yielding [] if x is None, otherwise x.", "[] if x is None else x", "expr"),
     ("Return an expression yielding 0 if n is negative, otherwise n.", "0 if n < 0 else n", "expr")),
    ("loops", "basic", ("For range(2, 9, 3), return the last value.", "8", "text"),
     ("A loop over [2, 4, 6] adds each value to 0. Return the total.", "12", "text")),
    ("functions", "intermediate", ("Return an expression calling f with x and keyword limit=3.", "f(x, limit=3)", "expr"),
     ("Return a lambda expression accepting x and returning x squared.", "lambda x: x**2", "expr")),
    ("lists", "basic", ("Return a shallow copy expression for list items using slicing.", "items[:]", "expr"),
     ("Return an expression appending x to list items in place.", "items.append(x)", "expr")),
    ("dictionaries", "intermediate", ("Return an expression retrieving key k from mapping with default 0.", "mapping.get(k, 0)", "expr"),
     ("Return an expression iterating key-value pairs from mapping.", "mapping.items()", "expr")),
    ("slicing", "intermediate", ("Return an expression reversing sequence seq using slicing.", "seq[::-1]", "expr"),
     ("Return an expression selecting the first three elements of seq.", "seq[:3]", "expr")),
    ("strings", "intermediate", ("Return an expression removing leading and trailing whitespace from text.", "text.strip()", "expr"),
     ("Return an expression joining strings in parts with a comma separator.", "','.join(parts)", "expr")),
    ("exceptions", "basic", ("Return the built-in exception raised by int('abc').", "ValueError", "text"),
     ("Return the exception raised by accessing index 4 of an empty list.", "IndexError", "text")),
    ("files", "intermediate", ("Return an open expression for reading path as UTF-8 text.", "open(path, encoding='utf-8')", "expr"),
     ("Return an expression reading all text from file handle f.", "f.read()", "expr")),
    ("json", "intermediate", ("Return an expression parsing JSON string s with the json module.", "json.loads(s)", "expr"),
     ("Return an expression serializing obj to JSON with sorted keys.", "json.dumps(obj, sort_keys=True)", "expr")),
    ("structures", "intermediate", ("Return an expression constructing a set from iterable values.", "set(values)", "expr"),
     ("Return an expression creating an empty deque via collections.deque.", "collections.deque()", "expr")),
    ("algorithms", "advanced", ("A sorted list has 16 items. How many halvings reduce 16 to 1?", "4", "text"),
     ("Return the time complexity of one pass over n items with constant work each.", "O(n)", "text")),
    ("debugging", "intermediate", ("A function uses a-b but must add a and b. Return the corrected expression.", "a+b", "expr"),
     ("A loop uses range(3) but needs indices 0 through 3 inclusive. Return the corrected range expression.", "range(4)", "expr")),
    ("correction", "advanced", ("A function returns sorted(items) but must reverse sort items. Return the corrected expression.", "sorted(items, reverse=True)", "expr"),
     ("A function uses len(xs)-1 as the final element index. Return an equivalent index expression.", "-1", "expr")),
    ("testing", "intermediate", ("In unittest, return an assertion expression comparing actual and expected using self.", "self.assertEqual(actual, expected)", "expr"),
     ("Return the unittest context manager expression on self checking ValueError.", "self.assertRaises(ValueError)", "expr")),
    ("edge_cases", "advanced", ("Return an expression calculating the mean of values, or None when empty.", "sum(values)/len(values) if values else None", "expr"),
     ("Return an expression retrieving the first item of xs, or None if xs is empty.", "xs[0] if xs else None", "expr")),
    ("formatting", "basic", ("Return an f-string expression formatting value to two decimal places.", "f'{value:.2f}'", "expr"),
     ("Return a Python expression joining strings parts with newline separators.", "'\\n'.join(parts)", "expr")),
)

CASES = tuple({"id": f"py-{category}-{i}", "category": category, "difficulty": level,
               "prompt": prompt, "expected": expected, "scoring": method}
              for category, level, *entries in GROUPS
              for i, (prompt, expected, method) in enumerate(entries, 1))

# Previously inspected cases remain in the scored regression portion.
QUALIFICATION_CASES = CASES + python_holdout.CASES

# Separate practice cases never contribute to qualification evidence.
DEVELOPMENT_CASES = (
    {"id": "dev-condition", "category": "conditions", "difficulty": "basic", "scoring": "expr",
     "prompt": "Return an expression yielding 1 when y is None, otherwise y.", "expected": "1 if y is None else y"},
    {"id": "dev-list", "category": "lists", "difficulty": "basic", "scoring": "expr",
     "prompt": "Return an expression for the length of values.", "expected": "len(values)"},
    {"id": "dev-error", "category": "exceptions", "difficulty": "basic", "scoring": "text",
     "prompt": "Return the exception raised by {}['missing'].", "expected": "KeyError"},
    {"id": "dev-json", "category": "json", "difficulty": "intermediate", "scoring": "expr",
     "prompt": "Return an expression parsing JSON text using json and variable text.", "expected": "json.loads(text)"},
)

_PRACTICE = (
    ("syntax", "Return an expression for the singleton set containing value.", "{value}", "expr"),
    ("variables", "Given a = 3 and b = a then a = 8, return the value of b.", "3", "text"),
    ("conditions", "Return an expression clamping n to at least zero using max.", "max(n, 0)", "expr"),
    ("loops", "How many iterations does range(1, 8, 2) produce?", "4", "text"),
    ("functions", "Return an expression calling transform with data and keyword strict=True.", "transform(data, strict=True)", "expr"),
    ("lists", "Return an expression removing the last item from seq by slicing.", "seq[:-1]", "expr"),
    ("dicts", "Return an expression retrieving key name from config with default 'default'.", "config.get(name, 'default')", "expr"),
    ("slices", "Return a slice expression selecting elements of seq at even indices.", "seq[::2]", "expr"),
    ("strings", "Return an expression converting label to lowercase.", "label.lower()", "expr"),
    ("exceptions", "What exception class does 1 / 0 raise?", "ZeroDivisionError", "text"),
    ("files", "Return the open mode string for appending binary data.", "ab", "text"),
    ("serialization", "Return an expression writing data as JSON to file handle f using json.", "json.dump(data, f)", "expr"),
    ("structures", "Return an expression constructing a tuple from iterable values.", "tuple(values)", "expr"),
    ("algorithms", "How many comparisons does a linear scan of 12 items make in the worst case?", "12", "text"),
    ("debugging", "A loop needs indices 1, 2, 3. Return the range expression.", "range(1, 4)", "expr"),
    ("testing", "Give the unittest assertion expression on self checking x is None.", "self.assertIsNone(x)", "expr"),
)
DEVELOPMENT_CASES += tuple({"id": "dev-" + category, "category": category, "difficulty": "practice",
                            "prompt": prompt, "expected": expected, "scoring": scoring}
                           for category, prompt, expected, scoring in _PRACTICE)


class NormalizeNoneIdentity(ast.NodeTransformer):
    """Canonicalize only a negated None identity test with swapped branches."""
    def visit_IfExp(self, node):
        self.generic_visit(node)
        test = node.test
        if (isinstance(test, ast.Compare) and isinstance(test.left, ast.Name)
                and len(test.ops) == 1 and isinstance(test.ops[0], ast.IsNot)
                and len(test.comparators) == 1 and isinstance(test.comparators[0], ast.Constant)
                and test.comparators[0].value is None):
            test.ops = [ast.Is()]
            node.body, node.orelse = node.orelse, node.body
        return node


def matches(case, answer):
    if not isinstance(answer, str) or len(answer) > 512:
        return False
    if case["scoring"] == "text":
        return answer.strip() == case["expected"]
    try:
        def shape(source):
            tree = ast.parse(source.strip(), mode="eval")
            return ast.dump(NormalizeNoneIdentity().visit(tree), include_attributes=False)
        return shape(answer) == shape(case["expected"])
    except (SyntaxError, ValueError, RecursionError):
        return False


def fingerprint():
    payload = {"version": 3, "cases": QUALIFICATION_CASES, "normalization": "none-identity-v1"}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":")).encode()).hexdigest()


def development_fingerprint():
    return hashlib.sha256(json.dumps(DEVELOPMENT_CASES, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":")).encode()).hexdigest()
