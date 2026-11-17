# -*- coding: utf-8 -*-
"""Dump the raw 69shuba search response to see why it has no results."""
import io
import re
import sys
import time

import undetected_chromedriver as uc

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

Q = sys.argv[1] if len(sys.argv) > 1 else "重生高考前99天"

opts = uc.ChromeOptions()
opts.add_argument("--start-minimized")
opts.add_argument("--disable-gpu")
driver = uc.Chrome(options=opts, version_main=157)
try:
    driver.get("https://www.69shuba.com/")
    for _ in range(20):
        time.sleep(1.5)
        if driver.title and "Just a moment" not in driver.title:
            break
    js = """
    const q = arguments[0];
    const done = arguments[arguments.length - 1];
    const fd = new FormData();
    fd.append('searchkey', q);
    fetch('/modules/article/search.php', {method: 'POST', body: fd,
           credentials: 'include'})
      .then(r => r.text())
      .then(t => done('OK\\n' + t))
      .catch(e => done('ERR ' + e));
    """
    res = driver.execute_async_script(js, Q)
    html = res.split("\n", 1)[1] if isinstance(res, str) and res.startswith("OK\n") else str(res)
    txt = re.sub(r"<script[\s\S]*?</script>", "", html)
    txt = re.sub(r"<[^>]+>", " ", txt)
    txt = re.sub(r"\s+", " ", txt)
    print("TEXT:", txt[:1500])
    print()
    print("RAW head:", html[:800])
finally:
    driver.quit()
