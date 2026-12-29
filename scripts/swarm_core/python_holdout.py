"""Independent Python qualification cases authored by Opus and reviewed locally.

These are separate from the development set. Do not tune prompts against them.
"""

SPECS = (
    ("syntax", "Write one conditional expression yielding 'even' when integer number is divisible by 2 and 'odd' otherwise.", "'even' if number % 2 == 0 else 'odd'", "expr"),
    ("variables", "Given first = [1, 2]; second = first; second += [3], return the final value of first as a list literal.", "[1, 2, 3]", "text"),
    ("conditions", "Write an expression true when integer year is a Gregorian leap year.", "year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)", "expr"),
    ("loops", "Starting at total = 0, add each index in range(10, 0, -3) to total. Return the final integer.", "22", "text"),
    ("functions", "A function append_item(item, bucket=[]) appends item to bucket and returns bucket. After append_item(1), what does append_item(2) return? Give the list literal.", "[1, 2]", "text"),
    ("lists", "Flatten list of lists matrix exactly one level using a list comprehension, preserving order.", "[item for row in matrix for item in row]", "expr"),
    ("dictionaries", "Invert dictionary mapping with unique hashable values using a dictionary comprehension.", "{value: key for key, value in mapping.items()}", "expr"),
    ("slicing", "Return a slice of list values taking every second element backwards from the last.", "values[::-2]", "expr"),
    ("strings", "Return an expression reversing the whitespace-separated words in sentence and joining them with single spaces.", "' '.join(reversed(sentence.split()))", "expr"),
    ("exceptions", "Which built-in exception class does (1, 2, 3).index(4) raise? Give the class name only.", "ValueError", "text"),
    ("files", "Which single-character open mode creates a new file for writing and raises FileExistsError if it exists? Give the character only.", "x", "text"),
    ("json", "With json imported, serialize dictionary payload to JSON with sorted keys and no whitespace after item and key separators.", "json.dumps(payload, sort_keys=True, separators=(',', ':'))", "expr"),
    ("structures", "Which collections class supports appending and popping at both ends in approximately O(1) time and accepts maxlen? Give the class name.", "deque", "text"),
    ("algorithms", "Standard binary search examines one middle element and discards it and the impossible half each step. What is the maximum number examined for 1000 distinct sorted elements? Give an integer.", "10", "text"),
    ("debugging", "A function uses counter += 1, but counter exists only at module level and no global declaration is present. Give the most specific built-in exception class.", "UnboundLocalError", "text"),
    ("correction", "Correct sum(scores) / len(scores) to return the same mean for nonempty list scores and 0.0 when empty. Give one expression.", "sum(scores) / len(scores) if scores else 0.0", "expr"),
    ("testing", "In unittest.TestCase, which method runs after each test even if the test raised, provided setUp succeeded? Give the method name.", "tearDown", "text"),
    ("edge_cases", "What integer does Python 3 expression -7 // 2 evaluate to?", "-4", "text"),
    ("formatting", "Write an f-string expression formatting float amount with comma thousands separators and exactly two decimal places.", "f'{amount:,.2f}'", "expr"),
)

CASES = tuple({"id": f"py-holdout-{category}", "category": category, "difficulty": "intermediate",
               "prompt": prompt, "expected": expected, "scoring": scoring}
              for category, prompt, expected, scoring in SPECS)
