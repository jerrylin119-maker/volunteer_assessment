"""入口網站通行證:有效、過期、簽章、簽發者、重放、沒有密鑰、帳號表沒有這個人。"""
import hashlib
import hmac
import tempfile
import unittest
from pathlib import Path

import sso
from utils import auth, cloud_accounts, db, portal_entry, sso_login

SECRET = "sso-test-secret"
NOW = 1_700_000_000
ROOT = Path(__file__).resolve().parent.parent


def ident(acct, role, unit="", battalion=""):
    return {"acct": acct, "unit": unit, "role": role, "battalion": battalion}


def sign(acct, role, unit="", battalion="", nonce="n-1", now=NOW, secret=SECRET):
    return sso.sign_token(secret, ident(acct, role, unit, battalion), now=now, nonce=nonce)


def forged(**overrides):
    claims = {
        "acct": "nobody",
        "unit": "",
        "role": "admin",
        "battalion": "",
        "exp": NOW + sso.TOKEN_TTL,
        "nonce": "n-forged",
        "iss": "portal",
    }
    claims.update(overrides)
    payload = sso.b64url_encode(sso.canonical_json(claims).encode("utf-8"))
    sig = sso.b64url_encode(hmac.new(SECRET.encode(), payload.encode("ascii"), hashlib.sha256).digest())
    return payload + "." + sig


def units_shown(user):
    """跟畫面一樣決定看得到哪些分隊。業務科不過濾;大隊用大隊名稱;分隊只用自己的 units。"""
    if user["role"] == "unit":
        return list(user.get("units") or [])
    battalion = None if user["role"] == "hq" else user["battalion"]
    return [row["name"] for row in db.list_units(battalion)]


class PortalVectorTests(unittest.TestCase):
    def test_copied_verifier_matches_portal_vector(self):
        claims = sso.verify_token(
            sso.TEST_VECTOR["secret"], sso.TEST_VECTOR["token"], now=sso.TEST_VECTOR["now"])
        self.assertEqual(claims, sso.TEST_VECTOR["claims"])


class SecretTests(unittest.TestCase):
    def test_read_secret_missing_blank_and_trimmed(self):
        self.assertEqual(sso_login.read_secret({}), "")
        self.assertEqual(sso_login.read_secret({"SSO_SHARED_SECRET": ""}), "")
        self.assertEqual(sso_login.read_secret({"SSO_SHARED_SECRET": "   "}), "")
        self.assertEqual(sso_login.read_secret({"SSO_SHARED_SECRET": None}), "")
        self.assertEqual(sso_login.read_secret({"SSO_SHARED_SECRET": "  abc  "}), "abc")

    def test_readme_and_example_name_the_secret(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        example = (ROOT / ".streamlit" / "secrets.toml.example").read_text(encoding="utf-8")
        self.assertIn("SSO_SHARED_SECRET", readme)
        self.assertIn("SSO_SHARED_SECRET", example)
        self.assertIn(sso_login.EXPIRED_MSG, readme)


class TokenFailureTests(unittest.TestCase):
    def setUp(self):
        self.store = sso_login.NonceStore()

    def _handle(self, token, secret=SECRET, now=NOW + 1):
        session = {}
        params = {"sso": token, "keep": "1"}
        notice, handled = sso_login.handle(
            session, params, secret=secret, store=self.store, accounts={}, now=now)
        return session, params, notice, handled

    def test_expired(self):
        token = sign("someone", "admin", nonce="n-expired")
        session, params, notice, handled = self._handle(token, now=NOW + sso.TOKEN_TTL + sso.CLOCK_SKEW + 1)
        self.assertEqual(notice, sso_login.EXPIRED_MSG)
        self.assertNotIn("user", session)
        self.assertNotIn("sso", params)
        self.assertTrue(handled)

    def test_bad_signature(self):
        token = sign("someone", "admin", nonce="n-bad-sig")
        head, sig = token.split(".")
        broken = head + "." + ("A" if not sig.startswith("A") else "B") + sig[1:]
        session, params, notice, _ = self._handle(broken)
        self.assertEqual(notice, sso_login.EXPIRED_MSG)
        self.assertNotIn("user", session)
        self.assertNotIn("sso", params)
        # 簽章不對不消費 nonce,同一張修好的通行證還能用
        again = sso_login.authenticate(token, SECRET, self.store, {}, now=NOW + 1)
        self.assertEqual(again["user"]["account"], "someone")

    def test_wrong_iss(self):
        session, params, notice, _ = self._handle(forged(iss="other", nonce="n-iss"))
        self.assertEqual(notice, sso_login.EXPIRED_MSG)
        self.assertNotIn("user", session)
        self.assertNotIn("sso", params)

    def test_missing_secret_ignores_token_and_keeps_password_login(self):
        token = sign("someone", "admin", nonce="n-missing-secret")
        for secret in ("", "   ", None):
            session = {}
            params = {"sso": token}
            notice, handled = sso_login.handle(
                session, params, secret=secret if secret is not None else "",
                store=self.store, accounts={}, now=NOW + 1)
            self.assertEqual(session, {}, secret)
            self.assertEqual(notice, "", secret)
            self.assertNotIn("sso", params)
            self.assertTrue(handled)
        self.assertEqual(sso_login.read_secret(), "")
        session = {}
        params = {"sso": token}
        notice, handled = sso_login.handle(
            session, params, store=self.store, accounts={}, now=NOW + 1)
        self.assertEqual(session, {})
        self.assertEqual(notice, "")
        self.assertNotIn("sso", params)
        self.assertTrue(handled)
        # 沒有密鑰時沒有消費 nonce,密鑰補上後同一張仍可登入
        outcome = sso_login.authenticate(token, SECRET, self.store, {}, now=NOW + 1)
        self.assertEqual(outcome["user"]["role"], "hq")
        self.assertFalse(outcome["ignored"])

    def test_replay(self):
        token = sign("someone", "admin", nonce="n-replay")
        first = {}
        notice, _ = sso_login.handle(
            first, {"sso": token}, secret=SECRET, store=self.store, accounts={}, now=NOW + 1)
        self.assertEqual(notice, "")
        self.assertEqual(set(first), {"user"})
        self.assertEqual(first["user"]["account"], "someone")
        second = {}
        notice, _ = sso_login.handle(
            second, {"sso": token}, secret=SECRET, store=self.store, accounts={}, now=NOW + 1)
        self.assertEqual(notice, sso_login.EXPIRED_MSG)
        self.assertNotIn("user", second)

    def test_replay_is_remembered_by_cache_resource(self):
        first_store = sso_login.used_nonces()
        second_store = sso_login.used_nonces()
        self.assertIs(first_store, second_store)
        token = sign("cached-user", "admin", nonce="n-cache-replay")
        first = {}
        sso_login.handle(first, {"sso": token}, secret=SECRET, accounts={}, now=NOW + 1)
        self.assertIn("user", first)
        second = {}
        notice, _ = sso_login.handle(second, {"sso": token}, secret=SECRET, accounts={}, now=NOW + 1)
        self.assertNotIn("user", second)
        self.assertEqual(notice, sso_login.EXPIRED_MSG)

    def test_sso_removed_when_already_logged_in(self):
        token = sign("other", "admin", nonce="n-already")
        session = {"user": {"account": "kept", "role": "hq", "unit": None, "units": [], "battalion": None}}
        params = {"sso": token, "keep": "1"}
        notice, handled = sso_login.handle(
            session, params, secret=SECRET, store=self.store, accounts={}, now=NOW + 1)
        self.assertEqual(notice, "")
        self.assertTrue(handled)
        self.assertEqual(session["user"]["account"], "kept")
        self.assertNotIn("sso", params)
        self.assertEqual(params["keep"], "1")
        outcome = sso_login.authenticate(token, SECRET, self.store, {}, now=NOW + 1)
        self.assertEqual(outcome["user"]["account"], "other")


class AccountScopeTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old = (db.DATA_DIR, db.DB_PATH, db.UPLOAD_DIR)
        root = Path(self._tmp.name)
        db.DATA_DIR = root
        db.DB_PATH = root / "assessment.db"
        db.UPLOAD_DIR = root / "uploads"
        self.addCleanup(self._restore)
        self.addCleanup(self._tmp.cleanup)
        db.init_db()
        for battalion, names in auth._UNITS_BY_BATTALION.items():
            for name in names:
                db.add_unit(name, battalion)
        self.store = sso_login.NonceStore()

    def _restore(self):
        db.DATA_DIR, db.DB_PATH, db.UPLOAD_DIR = self._old

    def _login(self, token, accounts):
        session = {}
        params = {"sso": token}
        notice, _ = sso_login.handle(
            session, params, secret=SECRET, store=self.store, accounts=accounts, now=NOW + 1)
        self.assertNotIn("sso", params)
        return session, notice

    def test_valid_known_account_matches_password_login(self):
        called = []
        original = cloud_accounts.check

        def _forbid(*args, **kwargs):
            called.append(args)
            raise AssertionError("不應走到密碼核對")

        cloud_accounts.check = _forbid
        try:
            rec = {
                "account": "台東分隊", "org": "台東分隊", "role": "分隊", "display": "台東",
                "status": "啟用", "hash": "not-used", "salt": "not-used",
            }
            expected, msg = cloud_accounts.to_user(rec)
            self.assertEqual(msg, "")
            token = sign("台東分隊", "unit", unit="台東分隊", battalion="臺東大隊", nonce="n-known-unit")
            session, notice = self._login(token, {rec["account"]: rec})
        finally:
            cloud_accounts.check = original
        self.assertEqual(called, [])
        self.assertEqual(notice, "")
        self.assertEqual(set(session), {"user"})
        self.assertEqual(session["user"], expected)
        self.assertEqual(set(session["user"]), {"account", "role", "unit", "units", "battalion"})
        self.assertEqual(session["user"]["role"], "unit")
        self.assertEqual(session["user"]["units"], ["臺東救災義消分隊"])
        battalion_units = [row["name"] for row in db.list_units("臺東大隊")]
        self.assertIn("臺東救災義消分隊", battalion_units)
        self.assertLess(len(session["user"]["units"]), len(battalion_units))

    def test_unknown_admin_sees_all(self):
        token = sign("new-admin", "admin", nonce="n-unknown-admin")
        session, notice = self._login(token, {})
        self.assertEqual(notice, "")
        user = session["user"]
        self.assertEqual(user, {
            "account": "new-admin", "role": "hq", "unit": None, "units": [], "battalion": None,
        })
        shown = units_shown(user)
        self.assertEqual(shown, [row["name"] for row in db.list_units()])
        battalions = {row["battalion"] for row in db.list_units()}
        self.assertGreater(len(battalions), 1)
        self.assertEqual(len(shown), sum(len(names) for names in auth._UNITS_BY_BATTALION.values()))

    def test_unknown_battalion_sees_only_that_battalion(self):
        token = sign("new-battalion", "battalion", unit="關山義消大隊", battalion="關山義消大隊",
                     nonce="n-unknown-battalion")
        session, notice = self._login(token, {})
        self.assertEqual(notice, "")
        user = session["user"]
        self.assertEqual(user["role"], "battalion")
        self.assertEqual(user["battalion"], "關山大隊")
        self.assertIsNone(user["unit"])
        self.assertEqual(user["units"], [])
        shown = units_shown(user)
        self.assertEqual(shown, [row["name"] for row in db.list_units("關山大隊")])
        self.assertTrue(shown)
        other = [row["name"] for row in db.list_units("臺東大隊")]
        self.assertTrue(other)
        self.assertFalse(set(shown) & set(other))
        # 空的大隊名稱不能變成看全部
        empty = sign("new-battalion-2", "battalion", nonce="n-empty-battalion")
        session, notice = self._login(empty, {})
        self.assertEqual(notice, "")
        self.assertTrue(session["user"]["battalion"])
        self.assertEqual(units_shown(session["user"]), [])

    def test_unknown_unit_sees_only_its_unit(self):
        token = sign("new-unit", "unit", unit="台東分隊", battalion="台東大隊", nonce="n-unknown-unit")
        session, notice = self._login(token, {})
        self.assertEqual(notice, "")
        user = session["user"]
        self.assertEqual(user["role"], "unit")
        self.assertEqual(user["account"], "new-unit")
        self.assertEqual(user["units"], ["臺東救災義消分隊"])
        self.assertEqual(user["unit"], "臺東救災義消分隊")
        self.assertEqual(user["battalion"], "臺東大隊")
        self.assertEqual(units_shown(user), ["臺東救災義消分隊"])
        self.assertNotIn("臺東救護義消分隊", user["units"])
        # 通行證點名單一評核分隊時,不連同別名裡的其他分隊
        named = sign("zhiben-one", "unit", unit="知本救災義消分隊", battalion="臺東大隊", nonce="n-zhiben-one")
        session, notice = self._login(named, {})
        self.assertEqual(session["user"]["units"], ["知本救災義消分隊"])
        # 對照表把知本分隊對到兩個分隊,仍然只在臺東大隊裡面
        both = sign("zhiben", "unit", unit="知本分隊", battalion="臺東大隊", nonce="n-zhiben-both")
        session, notice = self._login(both, {})
        self.assertEqual(session["user"]["units"], ["知本救災義消分隊", "知本救護義消分隊"])
        self.assertFalse(set(session["user"]["units"]) & {row["name"] for row in db.list_units("關山大隊")})
        # 分隊通行證不能改看別的大隊
        cross = sign("cross", "unit", unit="台東分隊", battalion="關山大隊", nonce="n-cross")
        session, notice = self._login(cross, {})
        self.assertNotIn("user", session)
        self.assertIn("尚未對應", notice)

    def test_disabled_or_excluded_account_does_not_take_claim_scope(self):
        disabled = {
            "account": "new-admin", "org": "民力科", "role": "管理員", "display": "",
            "status": "停用", "hash": "h", "salt": "s",
        }
        token = sign("new-admin", "admin", nonce="n-disabled")
        session, notice = self._login(token, {disabled["account"]: disabled})
        self.assertNotIn("user", session)
        self.assertEqual(notice, "帳號或密碼錯誤")
        excluded = {
            "account": "tech", "org": "科技義消分隊", "role": "分隊", "display": "",
            "status": "啟用", "hash": "h", "salt": "s",
        }
        token = sign("tech", "admin", nonce="n-excluded")
        session, notice = self._login(token, {excluded["account"]: excluded})
        self.assertNotIn("user", session)
        self.assertEqual(notice, "此單位不在本次評核範圍")

    def test_password_login_still_works(self):
        self.assertFalse(cloud_accounts.enabled())
        auth.set_account("hq", "pw-test-1", "hq")
        user, msg = auth.verify("hq", "pw-test-1")
        self.assertEqual(msg, "")
        self.assertEqual(user["account"], "hq")
        self.assertEqual(user["role"], "hq")
        failed, msg = auth.verify("hq", "wrong-password")
        self.assertIsNone(failed)
        self.assertEqual(msg, "帳號或密碼錯誤")


class AppWireTests(unittest.TestCase):
    """把 app.py 跑起來,確認登入畫面會顯示通行證錯誤,而且通過時寫進 session。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old_db = (db.DATA_DIR, db.DB_PATH, db.UPLOAD_DIR)
        self._old_initial = auth.INITIAL_FILE
        root = Path(self._tmp.name)
        db.DATA_DIR = root
        db.DB_PATH = root / "assessment.db"
        db.UPLOAD_DIR = root / "uploads"
        auth.INITIAL_FILE = root / "initial_accounts.csv"
        self.addCleanup(self._restore)
        self.addCleanup(self._tmp.cleanup)

    def _restore(self):
        db.DATA_DIR, db.DB_PATH, db.UPLOAD_DIR = self._old_db
        auth.INITIAL_FILE = self._old_initial

    def _app(self, token, secret):
        from streamlit.testing.v1 import AppTest

        app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30)
        if secret:
            app.secrets["SSO_SHARED_SECRET"] = secret
        if token is not None:
            app.query_params["sso"] = token
        app.run()
        return app

    def test_invalid_token_shows_message_and_portal_link_only(self):
        app = self._app("not-a-token", SECRET)
        self.assertFalse(app.exception)
        messages = [item.value for item in app.error]
        self.assertIn(sso_login.EXPIRED_MSG, messages)
        self.assertNotIn("user", app.session_state)
        self.assertNotIn("sso", app.query_params)
        self.assertEqual([item.label for item in app.text_input], [])
        page = " ".join(item.value for item in app.markdown)
        self.assertIn(portal_entry.DEFAULT_PORTAL_URL, page)
        self.assertIn("target='_top'", page)

    def test_without_secret_password_login_stays(self):
        app = self._app(None, "")
        self.assertFalse(app.exception)
        labels = [item.label for item in app.text_input]
        self.assertIn("帳號", labels)
        self.assertIn("密碼", labels)

    def test_valid_token_sets_user_session(self):
        token = sso.sign_token(SECRET, ident("portal-admin", "admin"), nonce="n-app-valid")
        app = self._app(token, SECRET)
        self.assertFalse(app.exception)
        user = app.session_state["user"]
        self.assertEqual(user["account"], "portal-admin")
        self.assertEqual(user["role"], "hq")
        self.assertIsNone(user["battalion"])
        self.assertNotIn("sso", app.query_params)
        self.assertNotIn(sso_login.EXPIRED_MSG, [item.value for item in app.error])


if __name__ == "__main__":
    unittest.main()


class PortalOnlyTests(unittest.TestCase):
    def test_portal_only_follows_the_secret(self):
        self.assertTrue(portal_entry.portal_only("abc"))
        self.assertFalse(portal_entry.portal_only(""))
        self.assertFalse(portal_entry.portal_only("   "))

    def test_portal_url_default_and_override(self):
        self.assertEqual(portal_entry.portal_url({}), portal_entry.DEFAULT_PORTAL_URL)
        self.assertEqual(portal_entry.portal_url({"PORTAL_URL": " https://example.org/x "}), "https://example.org/x")
        self.assertEqual(portal_entry.portal_url({"PORTAL_URL": "javascript:alert(1)"}), portal_entry.DEFAULT_PORTAL_URL)

    def test_app_shows_portal_gate_instead_of_password_form(self):
        app = (ROOT / "app.py").read_text(encoding="utf-8")
        self.assertIn("portal_entry.portal_only()", app)
        self.assertIn("portal_gate(sso_notice)", app)
