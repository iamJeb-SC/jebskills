import inspect
import unittest
import ado_read

class TestScopeField(unittest.TestCase):
    def test_types_with_acceptance_criteria(self):
        for t in ("User Story", "Maintenance", "Research", "Compliance"):
            self.assertEqual(ado_read.scope_field(t),
                             "Microsoft.VSTS.Common.AcceptanceCriteria")

    def test_types_without_it_fall_back_to_description(self):
        for t in ("Bug", "Task", "Epic", "Feature", "Defect", "Service Request"):
            self.assertEqual(ado_read.scope_field(t), "System.Description")

    def test_unknown_type_falls_back_to_description(self):
        self.assertEqual(ado_read.scope_field("Widget"), "System.Description")

class TestOwnership(unittest.TestCase):
    def test_owned_by_jon_passes(self):
        ado_read.assert_owned(
            {"System.AssignedTo": {"uniqueName": "Jon.Eberly@sevencorners.com"}}, 1)

    def test_someone_else_raises(self):
        with self.assertRaises(SystemExit):
            ado_read.assert_owned(
                {"System.AssignedTo": {"uniqueName": "lere.falana@sevencorners.com"}}, 1)

    def test_unassigned_raises(self):
        with self.assertRaises(SystemExit):
            ado_read.assert_owned({}, 1)

    def test_read_item_takes_check_owner_defaulting_to_true(self):
        sig = inspect.signature(ado_read.read_item)
        self.assertIn("check_owner", sig.parameters)
        self.assertIs(sig.parameters["check_owner"].default, True)

class TestRequestContentType(unittest.TestCase):
    def test_request_takes_content_type_defaulting_to_json_patch(self):
        sig = inspect.signature(ado_read.request)
        self.assertIn("content_type", sig.parameters)
        self.assertEqual(sig.parameters["content_type"].default,
                         "application/json-patch+json")
