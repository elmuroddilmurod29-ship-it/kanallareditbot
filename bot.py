"""
BOT.PY - VOLTA AI Entrypoint
Ushbu fayl asosiy Kanal Boshqaruv Boti (main.py) ni ishga tushiradi.
Render yoki boshqa hostinglarda bot.py yoki main.py buyrug'i birdek ishlaydi.
"""
import sys
import runpy

if __name__ == "__main__":
    runpy.run_module("main", run_name="__main__")
