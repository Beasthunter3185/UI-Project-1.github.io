"""What a developer model is told about looking things up (lookups.py)."""

ROUNDS, PER_ROUND = 4, 5

OFFER = f"""

Before you answer you may look at more of the repository. For that, reply with nothing but request
lines, at most {PER_ROUND}, each exactly like one of these:
=== READ: path/from/the/repo/root.py ===
=== SEARCH: text to find ===
=== LIST: path/of/a/folder ===
You get the results and are asked again, at most {ROUNDS} times. A file shown to you in full this way
may be replaced too. If you already know enough, answer right away with === FILE: ... === blocks."""

FORMAT = """=== FILE: path/from/the/repo/root.py ===
the whole new content of the file
=== END FILE ==="""
NO_TEXT = f"""

Your last reply had no text in it. There are no tools or functions to call here. Write plain text:
either request lines as described above, or your answer as file blocks, each exactly like this:
{FORMAT}"""

# Asked once when an answer has no usable block. Guessing which file a loose piece of code belongs
# to could replace a whole file with a few lines of it.
REMIND = f"""

Your last reply could not be used, because it has no file block in the required format. It was:
<<<
{{answer}}
>>>
Write it again as file blocks and nothing else. For each file you change, give its complete new
content, not only the changed lines, exactly like this, without a code fence:
{FORMAT}"""
