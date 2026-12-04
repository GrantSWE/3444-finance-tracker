import os
import tempfile
import unittest

import app as app_module


class FamilyManagementTests(unittest.TestCase):
    def setUp(self):
        self.temp_directory = tempfile.TemporaryDirectory()
        app_module.app.config.update(
            DATABASE=os.path.join(self.temp_directory.name, "family.db"),
            SECRET_KEY="family-test-secret",
            TESTING=True,
        )
        with app_module.app.app_context():
            app_module.init_db()
        self.parent = app_module.app.test_client()
        self.child = app_module.app.test_client()

    def tearDown(self):
        self.temp_directory.cleanup()

    def test_invitation_registration_permissions_and_unlink(self):
        self.assertEqual(self.parent.post("/register", data={"full_name": "Parent", "email": "parent@example.com", "username": "parent", "password": "ValidPassword1!"}).status_code, 302)
        self.assertEqual(self.parent.post("/api/family/enable", json={}).status_code, 200)
        invitation = self.parent.post("/api/family/invitations", json={}).get_json()
        self.parent.get("/logout")

        self.assertEqual(self.child.post("/register", data={"full_name": "Child", "email": "child@example.com", "username": "child", "password": "ValidPassword1!", "invitation_code": invitation["code"]}).status_code, 302)
        child_state = self.child.get("/api/family").get_json()
        child_id = child_state["user"]["id"]
        self.assertEqual(child_state["user"]["role"], "child")
        self.assertEqual(self.child.post("/api/transactions", json={"title": "Blocked", "amount": 5, "type": "expense", "category": "Food", "date": "2026-12-01"}).status_code, 403)

        self.assertEqual(self.parent.post("/login", data={"username": "parent", "password": "ValidPassword1!"}).status_code, 302)
        managed = self.parent.post("/api/transactions", json={"user_id": child_id, "title": "Managed", "amount": 5, "type": "expense", "category": "Food", "date": "2026-12-01"})
        self.assertEqual(managed.status_code, 201)
        self.assertEqual(self.parent.post(f"/api/family/unlink/{child_id}", json={}).status_code, 200)
        self.assertEqual(self.parent.get(f"/api/transactions?user_id={child_id}").status_code, 403)
        self.assertEqual(self.child.post("/api/transactions", json={"title": "Restored", "amount": 5, "type": "expense", "category": "Food", "date": "2026-12-01"}).status_code, 201)

    def test_invalid_invitation_does_not_create_account(self):
        response = self.child.post("/register", data={"full_name": "Invalid", "email": "invalid@example.com", "username": "invalid", "password": "ValidPassword1!", "invitation_code": "not-valid"})
        self.assertEqual(response.status_code, 200)
        with app_module.app.app_context():
            self.assertIsNone(app_module.get_db().execute("SELECT id FROM users WHERE username = 'invalid'").fetchone())


if __name__ == "__main__":
    unittest.main()
