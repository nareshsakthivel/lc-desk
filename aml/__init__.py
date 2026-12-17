"""AML side of the information barrier (D34).

Trade code may import only get_hold and risk_track from aml.gate (D45, tests/test_aml_barrier.py). Everything with red-flag
detail (mock screening data, risk tools, the AML store writers) lives here.
"""
