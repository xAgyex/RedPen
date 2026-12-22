"""Marks what the AI read, double-checking plain arithmetic with exact fractions."""
import math
import re
from fractions import Fraction

CORRECT, WRONG, BLANK, SKIP = "Correct", "Wrong", "Blank", "Don't count"
VERDICTS = [CORRECT, WRONG, BLANK, SKIP]
DIGITS = "0123456789"


class BadMath(Exception):
    pass


# ---------- Arithmetic ----------
# "3/4" without spaces is a fraction, so 3 ÷ 1/2 is 6. "2 1/2" is a mixed number.

def _tokens(source):
    c = source.replace("of", "*").replace("=", " ").strip()
    n, i, out = len(c), 0, []

    def digits(j):
        while j < n and c[j] in DIGITS:
            j += 1
        return j

    def fraction(start):
        a = digits(start)
        if a == start or a >= n or c[a] != "/":
            return None
        b = digits(a + 1)
        if b == a + 1 or (b < n and c[b] in ".^") or int(c[a + 1:b]) == 0:
            return None
        return Fraction(int(c[start:a]), int(c[a + 1:b])), b

    while i < n:
        ch = c[i]
        if ch.isspace():
            i += 1
            continue
        if ch in DIGITS or ch == ".":
            tight = bool(out) and out[-1] in ("^", "/")
            found = None if tight else fraction(i)
            if found:
                out.append(found[0])
                i = found[1]
                continue
            literal, j, places = "", i, 0
            while j < n:
                if c[j] in DIGITS:
                    literal += c[j]
                    j += 1
                elif c[j] == "," and literal and digits(j + 1) == j + 4:
                    j += 1
                else:
                    break
            if j < n and c[j] == ".":
                end = digits(j + 1)
                places = end - j - 1
                literal += c[j + 1:end]
                j = end
            if not literal or len(literal) > 18:
                raise BadMath
            value = Fraction(int(literal), 10 ** places)
            if places == 0 and not tight:
                k = j
                while k < n and c[k] == " ":
                    k += 1
                part = fraction(k) if k > j else None
                if part:
                    value += part[0]
                    j = part[1]
            out.append(value)
            i = j
            continue
        if ch in "+()^%√/÷":
            out.append(ch)
        elif ch in "-−–":
            out.append("-")
        elif ch in "×*·⋅":
            out.append("*")
        elif ch in "²³":
            out += ["^", Fraction(2 if ch == "²" else 3)]
        else:
            raise BadMath
        i += 1
    return out


class _Parser:
    def __init__(self, tokens):
        self.t, self.i = tokens, 0

    def peek(self):
        return self.t[self.i] if self.i < len(self.t) else None

    def take(self, op):
        if isinstance(self.peek(), str) and self.peek() == op:
            self.i += 1
            return True
        return False

    def sum(self):
        left = self.product()
        while True:
            if self.take("+"):
                left += self.product()
            elif self.take("-"):
                left -= self.product()
            else:
                return left

    def product(self):
        left = self.unary()
        while True:
            if self.take("*"):
                left *= self.unary()
            elif self.take("÷") or self.take("/"):
                right = self.unary()
                if right == 0:
                    raise BadMath
                left /= right
            elif self.peek() in ("(", "√"):
                left *= self.unary()
            else:
                return left

    def unary(self):
        if self.take("-"):
            return -self.unary()
        if self.take("+"):
            return self.unary()
        base = self.postfix()
        if self.take("^"):
            e = self.unary()
            if e.denominator != 1 or abs(e) > 64 or (base == 0 and e < 0):
                raise BadMath
            return Fraction(base ** int(e))
        return base

    def postfix(self):
        value = self.primary()
        while self.take("%"):
            value /= 100
        return value

    def primary(self):
        if self.take("("):
            value = self.sum()
            if not self.take(")"):
                raise BadMath
            return value
        if self.take("√"):
            v = self.postfix()
            if v < 0:
                raise BadMath
            root = Fraction(math.isqrt(v.numerator), math.isqrt(v.denominator))
            if root * root != v:
                raise BadMath
            return root
        if isinstance(self.peek(), Fraction):
            self.i += 1
            return self.t[self.i - 1]
        raise BadMath


def evaluate(source):
    """Exact value of an arithmetic expression, or None if it isn't one."""
    try:
        parser = _Parser(_tokens(source))
        value = parser.sum()
        return value if parser.i == len(parser.t) else None
    except (BadMath, RecursionError):
        return None


def to_text(v, prefer_decimal=False):
    if v.denominator == 1:
        return str(v.numerator)
    if prefer_decimal:
        for places in range(1, 10):
            if 10 ** places % v.denominator == 0:
                return f"{float(v):.{places}f}"
    whole, rest = divmod(abs(v.numerator), v.denominator)
    sign = "-" if v < 0 else ""
    return f"{sign}{whole} {rest}/{v.denominator}" if whole else f"{sign}{rest}/{v.denominator}"


# ---------- Comparing answers ----------

def _strip_variable(s):
    return re.sub(r"^\s*[A-Za-z]?\s*=\s*", "", s)


def _plain(s):
    s = _strip_variable(s).lower().replace("−", "-")
    return "".join(ch for ch in s if not ch.isspace() and ch not in ",$")


def _parse(raw):
    """(value, remainder, unit, decimal places) or None."""
    s, unit, remainder = _strip_variable(raw).strip(), "", None
    if "$" in s:
        s, unit = s.replace("$", ""), "$"
    m = re.search(r"\s*(?:r|R|rem|remainder)\.?\s*([0-9]+)$", s)
    if m:
        remainder, s = int(m[1]), s[:m.start()]
    else:
        m = re.search(r"\s*[A-Za-z°]+(²|³|\^[23])?\.?$", s)
        if m:
            unit = re.sub(r"[\s.]", "", m[0].lower().replace("²", "^2").replace("³", "^3"))
            s = s[:m.start()]
    s = s.strip()
    if not re.fullmatch(r"[-−]?[0-9.,/ ]+%?", s):
        return None
    value = evaluate(s)
    if value is None:
        return None
    decimals = 0 if "/" in s or "." not in s else sum(ch in DIGITS for ch in s.split(".")[1])
    return value, remainder, unit, decimals


def compare(a, b):
    """'same', 'different', or 'unknown' when only the AI can judge."""
    if _plain(a) == _plain(b):
        return "same"
    x, y = _parse(a), _parse(b)
    if not x or not y or x[2] != y[2]:
        return "unknown"
    rx, ry = x[1] or 0, y[1] or 0
    if (x[1] is None) != (y[1] is None) and (rx or ry):
        return "different" if x[0].denominator == y[0].denominator == 1 else "unknown"
    return "same" if x[0] == y[0] and rx == ry else "different"


def check(answer, expression):
    """Does an answer agree with the expression worked out here?"""
    exact, given = evaluate(expression), _parse(answer)
    if exact is None or not given:
        return "unknown"
    value, remainder, _, decimals = given
    if remainder is not None:
        parts = [evaluate(p) for p in expression.split("÷")]
        if len(parts) != 2 or None in parts or any(p.denominator != 1 for p in parts):
            return "unknown"
        return "same" if divmod(int(parts[0]), int(parts[1])) == (value, remainder) else "different"
    if value == exact:
        return "same"
    # 10 ÷ 3 answered as 3.33 is a rounding, not a mistake.
    if decimals and abs(value - exact) <= Fraction(1, 2 * 10 ** decimals):
        return "same"
    return "different"


# ---------- Marking ----------

def mark(item, width, height):
    """Turn one item from the AI into a marked problem."""
    correct = item["correct_answer"].strip()
    student = (item["student_answer"] or "").strip()
    expression = item["expression"] or ""
    reason, overridden = "", False
    unanswerable = not correct  # The question isn't printed, such as numbers read aloud.

    if check(correct, expression) == "different":
        computed = to_text(evaluate(expression), "." in expression)
        reason = f"The app worked out {computed}, but the AI said {correct}."
        correct, overridden = computed, True

    if unanswerable:
        verdict = SKIP
        reason = "The question isn't printed on the page, so this isn't counted. Mark it yourself."
    elif not student:
        verdict = BLANK
    else:
        same = compare(student, correct)
        if same == "same" and (item["is_correct"] or overridden):
            verdict = CORRECT
        elif same == "same":
            verdict = WRONG
            reason = reason or "Same value, but possibly not in the form the question asked for."
        elif same == "different":
            verdict = WRONG
            if item["is_correct"] and not overridden:
                reason = "The AI accepted this answer, but the numbers don't match."
        else:
            verdict = CORRECT if item["is_correct"] else WRONG
    if not item["is_legible"]:
        reason = reason or "The handwriting is hard to read."

    b = item["answer_box"]
    xs = sorted(min(max(b[k], 0), width) for k in ("x1", "x2"))
    ys = sorted(min(max(b[k], 0), height) for k in ("y1", "y2"))
    w, h = max(xs[1] - xs[0], width * 0.03), max(ys[1] - ys[0], height * 0.015)
    x, y = min(xs[0], width - w), min(ys[0], height - h)
    return {"label": item["label"], "question": item["question"], "student": student,
            "correct": correct, "verdict": verdict, "reason": reason, "box": (x, y, x + w, y + h)}


def score(problems):
    """(right, total, percent, letter). Change the cut-offs to suit your school."""
    right = sum(p["verdict"] == CORRECT for p in problems)
    total = sum(p["verdict"] != SKIP for p in problems)
    percent = math.floor(100 * right / total + 0.5) if total else 0
    letter = next((l for cut, l in ((90, "A"), (80, "B"), (70, "C"), (60, "D")) if percent >= cut), "F")
    return right, total, percent, letter
