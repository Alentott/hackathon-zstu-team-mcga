import unittest


class ScopeTests(unittest.TestCase):
    def test_dimensions_and_subjects(self):
        from app.services.evidence_gate import scope_facts

        facts = scope_facts("本节不要求掌握双端队列。掌握栈和普通队列的出入顺序。了解读取操作。")
        self.assertIn(("双端队列", "depth", "not_required"), facts)
        self.assertNotIn(("双端队列", "depth", "required"), facts)
        self.assertIn(("栈", "depth", "required"), facts)
        self.assertIn(("普通队列", "depth", "required"), facts)
        self.assertIn(("读取操作", "depth", "understand"), facts)

    def test_rephrased_conflicts_and_exam_boundaries(self):
        from app.services.evidence_gate import group_scopes

        slides = [
            {"id": "a", "source_id": "a", "quote": "期末：递归不在考试范围。排序题必须做。树只需了解。"},
            {"id": "b", "source_id": "b", "quote": "期末：递归列入考试范围。排序题不必做。树要求掌握。"},
            {"id": "c", "source_id": "c", "quote": "期中：图不考。递归要求掌握。"},
            {"id": "d", "source_id": "d", "quote": "期末：图纳入考试范围。树不考。"},
        ]
        for ordered in (slides, slides[::-1]):
            groups = group_scopes(ordered)
            conflicts = {key[0]: set(ids) for key, ids in groups.items() if len(ids) > 1}
            self.assertEqual(conflicts, {label: {"a", "b"} for label in ("递归", "排序题", "树")})

    def test_claims_are_literal_and_selected(self):
        from app.services.claims import validate_claims

        selected = [{"id": "s", "role": "textbook", "quote": "读取栈顶不移除元素。"}]
        claim = {"kind": "quote", "text": selected[0]["quote"], "conditions": [], "evidence_ids": ["s"]}
        self.assertTrue(validate_claims([claim], selected))
        for patch in ({"text": "读取栈顶移除元素。"}, {"text": "读取栈顶不移除元素。另一个结论。"},
                      {"evidence_ids": ["foreign"]}, {"kind": "derived"}, {"conditions": ["仅限一次"]}):
            self.assertFalse(validate_claims([claim | patch], selected))
