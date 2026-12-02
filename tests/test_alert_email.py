from algo_dashboard.execution.alert_email import render_alert


def test_render_alert_html_and_plain_escape_and_structure():
    body = 'Source: api:GET:/x\nWorker: system\nCode: DHAN_UNAVAILABLE\nMessage: <script>boom</script>\nDetails: {"path": "/x", "n": 1}'
    plain, html = render_alert("critical", "DHAN_UNAVAILABLE in api", body)
    assert "<script>" not in html and "&lt;script&gt;" in html
    assert "CRITICAL" in html and "#b42318" in html
    assert '"path": "/x"' in html.replace("&quot;", '"')
    assert plain.startswith("[CRITICAL] DHAN_UNAVAILABLE in api") and "Code: DHAN_UNAVAILABLE" in plain


def test_empty_details_render_as_dash_and_unknown_severity_falls_back():
    _plain, html = render_alert("weird", "s", "Details: {}\nCode: X")
    assert "INFO" in html and "—" in html
