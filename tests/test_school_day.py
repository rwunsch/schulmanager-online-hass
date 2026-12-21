"""Synthetic offline tests for the proposed school-day sensors."""
import ast
from datetime import datetime
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT/'custom_components/schulmanager_online'
spec = importlib.util.spec_from_file_location('school_day_sensors', COMPONENT/'school_day_sensors.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
bounds = module.get_school_day_bounds

def lesson(start='09:00:00', end='09:45:00', date='2030-01-07', kind='regularLesson'):
    return dict(start_time=start, end_time=end, date=date, type=kind)

class SchoolDayTests(unittest.TestCase):
    def test_today_unsorted_and_overlapping(self):
        result = bounds({'today_lessons':[lesson('10:00','11:00'), lesson('09:00','12:00')]}, datetime(2030,1,7,16,59))
        self.assertEqual((result['start_time'],result['end_time']), ('09:00','12:00'))
        self.assertEqual(result['school_date'],'2030-01-07')
    def test_switch_at_17(self):
        result = bounds({'today_lessons':[lesson()], 'next_school_day':[lesson('10:00','11:00','2030-01-08')]}, datetime(2030,1,7,17))
        self.assertEqual((result['school_date'],result['start_time']), ('2030-01-08','10:00'))
    def test_free_and_cancelled_lessons_excluded(self):
        result = bounds({'today_lessons':[lesson('07:00','08:00',kind='freeHour'), lesson(), lesson('16:00','17:00',kind='cancelledLesson')]},datetime(2030,1,7,8))
        self.assertEqual((result['start_time'],result['end_time'],result['lesson_count']), ('09:00','09:45',1))
    def test_no_active_today_selects_next_day(self):
        result = bounds({'today_lessons':[lesson(kind='cancelledLesson')], 'next_school_day':[lesson(date='2030-01-09')]},datetime(2030,1,7,8))
        self.assertEqual(result['school_date'],'2030-01-09')
    def test_weekend_uses_next_school_day(self):
        result = bounds({'next_school_day':[lesson()]},datetime(2030,1,6,8))
        self.assertEqual(result['school_date'],'2030-01-07')
    def test_stale_today_ignored(self):
        result = bounds({'today_lessons':[lesson(date='2030-01-06')]},datetime(2030,1,7,8))
        self.assertEqual(result['lesson_count'],0)
    def test_empty_schedule(self):
        result = bounds({},datetime(2030,1,7,8))
        self.assertIsNone(result['start_time'])
        self.assertIsNone(result['school_date'])
    def test_missing_time_is_unknown_not_partial(self):
        result = bounds({'today_lessons':[lesson(),lesson(None,'12:00')]},datetime(2030,1,7,8))
        self.assertIsNone(result['start_time'])
        self.assertEqual(result['end_time'],'12:00')
    def test_invalid_time(self):
        result = bounds({'today_lessons':[lesson('invalid')]},datetime(2030,1,7,8))
        self.assertIsNone(result['start_time'])
    def test_separate_students(self):
        for start in ('09:00','10:00'):
            self.assertEqual(bounds({'today_lessons':[lesson(start)]},datetime(2030,1,7,8))['start_time'],start)
    def test_native_value_wiring(self):
        tree=ast.parse((COMPONENT/'sensor.py').read_text())
        cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='SchulmanagerOnlineSensor')
        native=next(n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name=='native_value')
        native.decorator_list=[]
        ns=dict(_empty_student_data=lambda info: {}, Optional=__import__('typing').Optional, SENSOR_SCHOOL_START='school_start', SENSOR_SCHOOL_END='school_end', get_school_day_bounds=bounds,dt_util=SimpleNamespace(now=lambda:datetime(2030,1,7,8)))
        exec(compile(ast.Module(body=[native],type_ignores=[]),'sensor.py','exec'),ns)
        obj=SimpleNamespace(student_id=1,institution_id=None,student_info={},coordinator=SimpleNamespace(get_student_data=lambda *_: {'today_lessons':[lesson()]}))
        for key,expected in [('school_start','09:00'),('school_end','09:45')]:
            obj.entity_description=SimpleNamespace(key=key)
            self.assertEqual(ns['native_value'](obj),expected)
        obj.coordinator.get_student_data=lambda *_: {'today_lessons':[]}
        self.assertIsNone(ns['native_value'](obj))
        obj.coordinator.get_student_data=lambda *_: None
        self.assertIsNone(ns['native_value'](obj))

if __name__ == '__main__': unittest.main(verbosity=2)
