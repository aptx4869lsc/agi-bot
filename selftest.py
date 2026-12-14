# -*- coding: utf-8 -*-
import sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
import rules, selfheal

tb = ('Traceback (most recent call last):\n'
      '  File "D:\\makefun-bot\\bot.py", line 268, in build_one\n'
      '    x = obj["files"]\n'
      'KeyError: \'files\'\n')
info = selfheal.parse_tb(tb)
print("parse_tb:", info)
print("sig:", selfheal._sig(info) if info else "")
if info:
    src = open(info["file"], encoding="utf-8", errors="replace").read()
    chunk, st = selfheal._fn_slice(src, info["func"], info["line"])
    print("slice lines:", st, "len:", len(chunk), "head:", chunk.splitlines()[0][:60])
print("compiles(bad):", selfheal._compiles("def f(:\n"))
blk = rules.prompt_block("tiny-spreadsheet-01-run-20261201")
print("rules block len:", len(blk))
print(blk[:600])
print("---budget---")
print(rules.budget_line("tiny-spreadsheet-01-run-20261201"))
