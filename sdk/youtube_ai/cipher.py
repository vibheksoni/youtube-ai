from __future__ import annotations

import re
from itertools import chain
from typing import Any, Callable


class CipherError(Exception):
    pass


def _find_object_from_startpoint(js: str, start: int) -> str:
    js = js[start:]
    if not js or js[0] not in "{[":
        raise CipherError(f"Invalid start point: {js[:20]!r}")
    stack = [js[0]]
    closers = {"{": "}", "[": "]", '"': '"', "/": "/"}
    i = 1
    last_char = js[0]
    while i < len(js):
        if not stack:
            break
        curr = js[i]
        ctx = stack[-1]
        if curr == closers.get(ctx):
            stack.pop()
            i += 1
            continue
        if ctx in ('"', "/"):
            if curr == "\\":
                i += 2
                continue
        else:
            if curr in closers:
                if not (curr == "/" and last_char not in "(,=:[]!&|?{};"):
                    stack.append(curr)
        if curr not in " \n":
            last_char = curr
        i += 1
    return js[:i]


def _throttling_array_split(js_array: str) -> list[str]:
    results: list[str] = []
    curr = js_array[1:]
    func_re = re.compile(r"function\([^)]*\)")
    while curr:
        if curr.startswith("function"):
            m = func_re.search(curr)
            if not m:
                break
            func_body = _find_object_from_startpoint(curr, m.end())
            full = curr[: m.end() + len(func_body)]
            results.append(full)
            curr = curr[len(full) + 1:]
        else:
            idx = curr.find(",")
            if idx == -1:
                results.append(curr.rstrip("]"))
                break
            results.append(curr[:idx])
            curr = curr[idx + 1:]
    return results


def _get_initial_function_name(js: str) -> str:
    patterns = [
        r"\b[cs]\s*&&\s*[adf]\.set\([^,]+\s*,\s*encodeURIComponent\s*\(\s*(?P<sig>[a-zA-Z0-9$]+)\(",
        r"\b[a-zA-Z0-9]+\s*&&\s*[a-zA-Z0-9]+\.set\([^,]+\s*,\s*encodeURIComponent\s*\(\s*(?P<sig>[a-zA-Z0-9$]+)\(",
        r'(?:\b|[^a-zA-Z0-9$])(?P<sig>[a-zA-Z0-9$]{2})\s*=\s*function\(\s*a\s*\)\s*{\s*a\s*=\s*a\.split\(\s*""\s*\)',
        r'(?P<sig>[a-zA-Z0-9$]+)\s*=\s*function\(\s*a\s*\)\s*{\s*a\s*=\s*a\.split\(\s*""\s*\)',
        r'(["\'])signature\1\s*,\s*(?P<sig>[a-zA-Z0-9$]+)\(',
        r"\.sig\|\|(?P<sig>[a-zA-Z0-9$]+)\(",
        r"\bc\s*&&\s*a\.set\([^,]+\s*,\s*\([^)]*\)\s*\(\s*(?P<sig>[a-zA-Z0-9$]+)\(",
        r"\bc\s*&&\s*[a-zA-Z0-9]+\.set\([^,]+\s*,\s*\([^)]*\)\s*\(\s*(?P<sig>[a-zA-Z0-9$]+)\(",
    ]
    for p in patterns:
        m = re.search(p, js)
        if m:
            return m.group("sig")
    raise CipherError("Could not find initial function name")


def _get_transform_plan(js: str) -> list[str]:
    name = re.escape(_get_initial_function_name(js))
    pattern = rf"{name}=function\(\w\){{[a-z=\.\(\"\)]*;(.*);(?:.+)}}"
    m = re.search(pattern, js)
    if not m:
        raise CipherError("Could not find transform plan")
    return m.group(1).split(";")


def _get_transform_object(js: str, var: str) -> list[str]:
    pattern = rf"var {re.escape(var)}={{(.*?)}};"
    m = re.search(pattern, js, re.DOTALL)
    if not m:
        raise CipherError(f"Could not find transform object {var}")
    return m.group(1).replace("\n", " ").split(", ")


def _reverse(arr: list, _: Any = None) -> list:
    return arr[::-1]


def _splice(arr: list, b: int) -> list:
    return arr[b:]


def _swap(arr: list, b: int) -> list:
    r = b % len(arr)
    return list(chain([arr[r]], arr[1:r], [arr[0]], arr[r + 1:]))


def _map_functions(js_func: str) -> Callable:
    mapper = (
        (r"{\w\.reverse\(\)}", _reverse),
        (r"{\w\.splice\(0,\w\)}", _splice),
        (r"{var\s\w=\w\[0\];\w\[0\]=\w\[\w\%\w.length\];\w\[\w\]=\w}", _swap),
        (r"{var\s\w=\w\[0\];\w\[0\]=\w\[\w\%\w.length\];\w\[\w\%\w.length\]=\w}", _swap),
    )
    for pattern, fn in mapper:
        if re.search(pattern, js_func):
            return fn
    raise CipherError(f"Could not map function: {js_func[:60]}")


def _get_transform_map(js: str, var: str) -> dict[str, Callable]:
    obj = _get_transform_object(js, var)
    mapper: dict[str, Callable] = {}
    for item in obj:
        name, func_body = item.split(":", 1)
        mapper[name] = _map_functions(func_body)
    return mapper


def _parse_function(js_func: str) -> tuple[str, int]:
    for pattern in (r"\w+\.(\w+)\(\w,(\d+)\)", r'\w+\[("\w+")\]\(\w,(\d+)\)'):
        m = re.search(pattern, js_func)
        if m:
            return m.group(1), int(m.group(2))
    raise CipherError(f"Could not parse function: {js_func}")


def get_signature(js: str, ciphered_sig: str) -> str:
    sig = list(ciphered_sig)
    plan = _get_transform_plan(js)
    var = re.match(r"^\w+\W", plan[0])
    if not var:
        raise CipherError("Could not extract transform variable")
    transform_map = _get_transform_map(js, var.group()[:-1])
    for js_func in plan:
        name, arg = _parse_function(js_func)
        sig = transform_map[name](sig, arg)
    return "".join(sig)


def _get_throttling_function_name(js: str) -> str:
    patterns = [
        r'a\.[a-zA-Z]\s*&&\s*\([a-z]\s*=\s*a\.get\("n"\)\)\s*&&\s*'
        r'\([a-z]\s*=\s*([a-zA-Z0-9$]+)(\[\d+\])?\([a-z]\)',
    ]
    for p in patterns:
        m = re.search(p, js)
        if m:
            if len(m.groups()) == 1:
                return m.group(1)
            idx = m.group(2)
            if idx:
                idx = idx.strip("[]")
                arr = re.search(rf'var {re.escape(m.group(1))}\s*=\s*(\[.+?\]);', js)
                if arr:
                    elements = [x.strip() for x in arr.group(1).strip("[]").split(",")]
                    return elements[int(idx)]
            return m.group(1)
    raise CipherError("Could not find throttling function name")


def _get_throttling_function_code(js: str) -> str:
    name = re.escape(_get_throttling_function_name(js))
    m = re.search(rf"{name}=function\(\w\)", js)
    if not m:
        raise CipherError("Could not find throttling function code")
    code = _find_object_from_startpoint(js, m.end())
    return m.group(0) + code


def _js_splice(arr: list, start: int, delete_count: int | None = None, *items: Any) -> list:
    try:
        if start > len(arr):
            start = len(arr)
        if start < 0:
            start = len(arr) - start
    except TypeError:
        start = 0
    if not delete_count or delete_count >= len(arr) - start:
        delete_count = len(arr) - start
    deleted = arr[start:start + delete_count]
    new_arr = arr[:start] + list(items) + arr[start + delete_count:]
    arr.clear()
    arr.extend(new_arr)
    return deleted


def _throttling_mod(d: list, e: int) -> int:
    return (e % len(d) + len(d)) % len(d)


def _throttling_reverse(d: list) -> None:
    rev = d.copy()[::-1]
    for i in range(len(rev)):
        d[i] = rev[i]


def _throttling_push(d: list, e: Any) -> None:
    d.append(e)


def _throttling_unshift(d: list, e: int) -> None:
    e = _throttling_mod(d, e)
    new = d[-e:] + d[:-e]
    d.clear()
    d.extend(new)


def _throttling_swap(d: list, e: int) -> None:
    e = _throttling_mod(d, e)
    d[0], d[e] = d[e], d[0]


def _throttling_cipher(d: list, e: str) -> None:
    h = list("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")
    f = 96
    this = list(e)
    copied = d.copy()
    for m, l in enumerate(copied):
        val = (h.index(l) - h.index(this[m]) + m - 32 + f) % len(h)
        this.append(h[val])
        d[m] = h[val]
        f -= 1


def _throttling_nested_splice(d: list, e: int) -> None:
    e = _throttling_mod(d, e)
    inner = _js_splice(d, e, 1, d[0])
    _js_splice(d, 0, 1, inner[0])


def _throttling_prepend(d: list, e: int) -> None:
    e = _throttling_mod(d, e)
    new = d[-e:] + d[:-e]
    d.clear()
    d.extend(new)


def _get_throttling_array(js: str) -> list[Any]:
    raw = _get_throttling_function_code(js)
    m = re.search(r",c=\[", raw)
    if not m:
        raise CipherError("Could not find throttling array")
    array_raw = _find_object_from_startpoint(raw, m.end() - 1)
    elements = _throttling_array_split(array_raw)
    result: list[Any] = []
    for el in elements:
        try:
            result.append(int(el))
            continue
        except ValueError:
            pass
        if el == "null":
            result.append(None)
            continue
        if el.startswith('"') and el.endswith('"'):
            result.append(el[1:-1])
            continue
        if el.startswith("function"):
            mapper = (
                (r"{for\(\w=\(\w%\w\.length\+\w\.length\)%\w\.length;\w--;\)\w\.unshift\(\w\.pop\(\)\)}", _throttling_unshift),
                (r"{\w\.reverse\(\)}", _throttling_reverse),
                (r"{\w\.push\(\w\)}", _throttling_push),
                (r";var\s\w=\w\[0\];\w\[0\]=\w\[\w\];\w\[\w\]=\w}", _throttling_swap),
                (r"case\s\d+", _throttling_cipher),
                (r"\w\.splice\(0,1,\w\.splice\(\w,1,\w\[0\]\)\[0\]\)", _throttling_nested_splice),
                (r";\w\.splice\(\w,1\)}", _js_splice),
                (r"\w\.splice\(-\w\)\.reverse\(\)\.forEach\(function\(\w\){\w\.unshift\(\w\)}\)", _throttling_prepend),
                (r"for\(var \w=\w\.length;\w;\)\w\.push\(\w\.splice\(--\w,1\)\[0\]\)}", _throttling_reverse),
            )
            for pattern, fn in mapper:
                if re.search(pattern, el):
                    result.append(fn)
                    break
            else:
                result.append(el)
            continue
        result.append(el)
    for i in range(len(result)):
        if result[i] is None:
            result[i] = result
    return result


def _get_throttling_plan(js: str) -> list[tuple]:
    raw = _get_throttling_function_code(js)
    m = re.search(r"try{", raw)
    if not m:
        raise CipherError("Could not find throttling plan")
    plan_raw = _find_object_from_startpoint(raw, m.end() - 1)
    steps = re.findall(r"c\[(\d+)\]\(c\[(\d+)\](,c\[(\d+)\]))?", plan_raw)
    result = []
    for s in steps:
        if s[3]:
            result.append((s[0], s[1], s[3]))
        else:
            result.append((s[0], s[1]))
    return result


def calculate_n(js: str, initial_n: str) -> str:
    arr = _get_throttling_array(js)
    plan = _get_throttling_plan(js)
    n_list = list(initial_n)
    for i in range(len(arr)):
        if arr[i] == "b":
            arr[i] = n_list
    for step in plan:
        func = arr[int(step[0])]
        if not callable(func):
            raise CipherError(f"Throttling array element not callable: {func}")
        first_arg = arr[int(step[1])]
        if len(step) == 2:
            func(first_arg)
        elif len(step) == 3:
            second_arg = arr[int(step[2])]
            func(first_arg, second_arg)
    return "".join(n_list)


def decipher_url(url: str, signature_cipher: str | None, js: str | None) -> str:
    from urllib.parse import parse_qs, urlparse, urlunparse, urlencode

    if not js:
        return url

    parsed = urlparse(url)
    qs = parse_qs(parsed.query)

    if signature_cipher:
        sc = parse_qs(signature_cipher)
        sig_url = sc.get("url", [url])[0]
        s = sc.get("s", [None])[0]
        sp = sc.get("sp", ["signature"])[0]
        if s:
            deciphered = get_signature(js, s)
            sig_parsed = urlparse(sig_url)
            sig_qs = parse_qs(sig_parsed.query)
            sig_qs[sp] = [deciphered]
            url = urlunparse((
                sig_parsed.scheme, sig_parsed.netloc, sig_parsed.path,
                sig_parsed.params, urlencode(sig_qs, doseq=True), sig_parsed.fragment,
            ))
            parsed = urlparse(url)
            qs = parse_qs(parsed.query)

    n = qs.get("n", [None])[0]
    if n:
        new_n = calculate_n(js, n)
        qs["n"] = [new_n]
        url = urlunparse((
            parsed.scheme, parsed.netloc, parsed.path,
            parsed.params, urlencode(qs, doseq=True), parsed.fragment,
        ))

    return url
