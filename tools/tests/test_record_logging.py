from wechat_decrypt_tool.request_logging import redact_sensitive_log_data, redact_sensitive_query_text


def test_record_queries_and_structured_fields_redact_source_identifiers():
    fields = ('pin_server_id', 'pin_generation', 'cursor', 'snapshot_version', 'post_id', 'q')
    query = '&'.join(f'{field}=record-marker' for field in fields)
    safe = redact_sensitive_query_text(f'/api/chat/calls?{query}&limit=10')
    assert 'record-marker' not in safe
    assert safe.endswith('&limit=10')
    assert redact_sensitive_log_data(dict.fromkeys(fields, 'record-marker')) == dict.fromkeys(fields, '<redacted>')
