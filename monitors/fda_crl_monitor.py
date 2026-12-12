nutes ago in 11s
1s
1s
0s
6s
Run if [ -f "biotech_radar_week1/run_daily.py" ]; then cd biotech_radar_week1; fi
Collecting requests>=2.31.0 (from -r requirements.txt (line 1))
  Downloading requests-2.34.2-py3-none-any.whl.metadata (4.8 kB)
Collecting charset_normalizer<4,>=2 (from requests>=2.31.0->-r requirements.txt (line 1))
  Downloading charset_normalizer-3.5.3-cp311-cp311-manylinux1_x86_64.manylinux_2_28_x86_64.manylinux_2_5_x86_64.whl.metadata (43 kB)
Collecting idna<4,>=2.5 (from requests>=2.31.0->-r requirements.txt (line 1))
  Downloading idna-3.22-py3-none-any.whl.metadata (7.2 kB)
Collecting urllib3<3,>=1.26 (from requests>=2.31.0->-r requirements.txt (line 1))
  Downloading urllib3-2.8.0-py3-none-any.whl.metadata (7.4 kB)
Collecting certifi>=2023.5.7 (from requests>=2.31.0->-r requirements.txt (line 1))
  Downloading certifi-2026.11.20-py3-none-any.whl.metadata (2.5 kB)
Downloading requests-2.34.2-py3-none-any.whl (73 kB)
Downloading charset_normalizer-3.5.3-cp311-cp311-manylinux1_x86_64.manylinux_2_28_x86_64.manylinux_2_5_x86_64.whl (263 kB)
Downloading idna-3.22-py3-none-any.whl (70 kB)
Downloading urllib3-2.8.0-py3-none-any.whl (135 kB)
Downloading certifi-2026.11.20-py3-none-any.whl (127 kB)
Installing collected packages: urllib3, idna, charset_normalizer, certifi, requests

Successfully installed certifi-2026.11.20 charset_normalizer-3.5.3 idna-3.22 requests-2.34.2 urllib3-2.8.0

[notice] A new release of pip is available: 26.3 -> 26.3.1
[notice] To update, run: pip install --upgrade pip
Traceback (most recent call last):
Scanning 10 tickers...
  -> ASND (Ascendis Pharma)
  File "/home/runner/work/monitor_catalyst.py/monitor_catalyst.py/run_daily.py", line 139, in <module>
    main()
  File "/home/runner/work/monitor_catalyst.py/monitor_catalyst.py/run_daily.py", line 130, in main
    total_alerts += run_fda_crl_monitor(conn, ticker, fda_q)
                    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "/home/runner/work/monitor_catalyst.py/monitor_catalyst.py/monitors/fda_crl_monitor.py", line 59, in run_fda_crl_monitor
    conn.execute(
sqlite3.ProgrammingError: Error binding parameter 3: type 'list' is not supported
Error: Process completed with exit code 1.
