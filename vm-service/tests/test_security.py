from nexora.security import hash_password,verify_password,issue_api_key,key_digest
def test_argon_password_hash():
 h=hash_password("correct horse battery staple"); assert h!="correct horse battery staple"; assert verify_password("correct horse battery staple",h); assert not verify_password("wrong",h)
def test_api_key_digest():
 raw,digest=issue_api_key(); assert raw.startswith("nx_live_"); assert digest==key_digest(raw); assert raw not in digest
