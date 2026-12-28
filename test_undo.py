import unittest
from datetime import date, timedelta

from tracker import Diary, Totals


class UndoTests(unittest.TestCase):
    def setUp(self):
        self.diary = Diary(":memory:")
        self.addCleanup(self.diary.db.close)

    def test_only_latest_entry_of_the_same_user_and_day(self):
        diary = self.diary
        day = date(2026, 12, 28)
        yesterday = day - timedelta(days=1)
        self.assertIsNone(diary.last(1, day))
        diary.add(1, yesterday, water=300)
        diary.add(1, day, water=200)
        first = diary.last(1, day)
        diary.add(1, day, name="бег", minutes=30, burned=300)
        last = diary.last(1, day)
        diary.add(2, day, eaten=100)

        self.assertFalse(diary.undo(1, day, first.id))
        self.assertFalse(diary.undo(2, day, last.id))
        self.assertFalse(diary.undo(1, yesterday, last.id))
        self.assertTrue(diary.undo(1, day, last.id))
        self.assertFalse(diary.undo(1, day, last.id))
        self.assertEqual(diary.last(1, day), first)
        self.assertEqual(diary.totals(1, day), Totals(water=200))
        self.assertEqual(diary.totals(1, yesterday), Totals(water=300))
        self.assertEqual(diary.totals(2, day), Totals(eaten=100))
