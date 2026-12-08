"""The time estimate shown while ticking knowledge points, and the points a new lesson starts with."""
import unittest

from test_profiles import ProfileDatabaseFixture
from course.classes import ensure_course_structure
from lecture import pacing

OPTIONS = dict(duration=45, lesson_type='new', detail='standard', examples=2, exercises=3)


def points(*names, state=None):
    return [{'id': i, 'name': name, 'state': state} for i, name in enumerate(names, 1)]


class PacingRules(unittest.TestCase):
    def test_a_name_lists_its_aspects_after_the_colon(self):
        self.assertEqual(pacing.aspects('条件概率：方向、交集与正分母'), 3)
        self.assertEqual(pacing.aspects('等式与一元一次方程'), 1)
        self.assertEqual(pacing.aspects('移项：'), 1)

    def test_three_ordinary_points_fill_a_45_minute_new_lesson(self):
        result = pacing.estimate(points('甲', '乙', '丙'), OPTIONS)
        self.assertEqual((result['verdict'], result['rounded']), ('fits', 45))
        self.assertEqual(result['note'], '预计约 45 分钟，45 分钟的课够用。')
        self.assertNotIn('字', result['note'])
        # Just over the period still fits, and the number shown does not exceed it.
        close = pacing.estimate(points('行程问题：相遇、追及与环形跑道', state='needs_support') + points('工程问题'), OPTIONS)
        self.assertEqual((close['minutes'], close['verdict'], close['rounded']), (48, 'fits', 45))

    def test_too_many_points_say_how_many_lessons_they_need(self):
        result = pacing.estimate(points(*'甲乙丙丁戊己庚辛'), OPTIONS)
        self.assertEqual(result['verdict'], 'over')
        self.assertIn('讲不完，建议分成 3 节', result['note'])
        self.assertEqual(pacing.estimate(points(*'甲乙丙丁'), OPTIONS)['verdict'], 'tight')
        self.assertEqual(pacing.estimate(points('甲'), {**OPTIONS, 'duration': 90})['verdict'], 'room')
        self.assertEqual(pacing.estimate([], OPTIONS)['verdict'], 'empty')

    def test_the_class_and_the_content_change_a_points_minutes_and_say_why(self):
        usual = pacing.estimate(points('甲'), OPTIONS)['points'][0]
        hard = pacing.estimate(points('条件概率：方向、交集与正分母', state='needs_support'), OPTIONS)['points'][0]
        easy = pacing.estimate(points('甲', state='mastered'), OPTIONS)['points'][0]
        self.assertEqual((usual['minutes'], easy['minutes']), (8, 4))
        self.assertEqual(hard['minutes'], 18)
        self.assertEqual(hard['why'], ['含 3 个方面', '不少学生还没掌握'])
        self.assertEqual(easy['why'], ['多数学生已掌握，可以带过'])
        # A review lesson goes faster through the same points.
        self.assertLess(pacing.estimate(points(*'甲乙丙丁'), {**OPTIONS, 'lesson_type': 'review'})['minutes'], 45)

    def test_recommendation_stays_in_the_first_untaught_chapter_and_fits_the_period(self):
        shelf = [{'id': 1, 'name': '已讲', 'chapter': '一', 'lessons': True}]
        shelf += [{'id': i, 'name': f'点{i}', 'chapter': '二'} for i in range(2, 8)]
        shelf += [{'id': 8, 'name': '下一章', 'chapter': '三'}]
        ids, note = pacing.recommend(shelf, OPTIONS)
        self.assertEqual(ids, [2, 3, 4])
        self.assertIn('「二」里还没备过课的 3 个知识点', note)
        self.assertEqual(pacing.recommend(shelf[-1:], OPTIONS)[0], [8])          # one point at least
        self.assertEqual(pacing.recommend(shelf[:1], OPTIONS)[0], [])            # all taught: nothing


class PacingApi(ProfileDatabaseFixture):
    def setUp(self):
        super().setUp()
        with self.fixture_db() as conn:
            ensure_course_structure(conn)
            self.course = conn.execute("SELECT id FROM courses WHERE preset_key='junior-math'").fetchone()['id']
            self.klass = conn.execute('SELECT id FROM classes WHERE course_id=%s', (self.course,)).fetchone()['id']
            self.students = [r['student_id'] for r in conn.execute(
                'SELECT student_id FROM class_students WHERE class_id=%s', (self.klass,))]
            # A library of its own: the demo points step aside, two chapters follow.
            conn.execute('UPDATE knowledge_points SET archived=true WHERE course_id=%s', (self.course,))
            for i, (name, chapter) in enumerate([('配方', '二次方程'), ('公式法', '二次方程'), ('判别式', '二次方程'),
                                                 ('根与系数', '二次方程'), ('因式分解法', '二次方程'), ('函数图像', '二次函数')]):
                conn.execute('INSERT INTO knowledge_points (id,name,course_id,chapter,position) VALUES (%s,%s,%s,%s,%s)',
                             (901 + i, name, self.course, chapter, i))

    def pacing(self, status=200, **body):
        response = self.client.post(f'/api/courses/{self.course}/lesson-pacing',
                                    json={'audience': f'class:{self.klass}', 'teaching_options': OPTIONS, **body})
        self.assertEqual(response.status_code, status, response.get_json())
        return response.get_json()

    def test_a_new_lesson_is_offered_the_first_untaught_points_that_fit(self):
        result = self.pacing(recommend=True, knowledge_ids=[])
        self.assertEqual(result['recommended'], [901, 902, 903])
        self.assertIn('「二次方程」', result['recommend_note'])
        self.assertEqual(result['verdict'], 'fits')
        # A lesson that teaches the first point moves the recommendation on.
        self.client.post('/api/course-tasks', json={'preparation_copy': True, 'course_id': self.course, 'title': '配方',
                                                    'knowledge_ids': [901], 'knowledge_names': []})
        self.assertEqual(self.pacing(recommend=True, knowledge_ids=[])['recommended'][0], 902)

    def test_points_the_class_has_not_mastered_take_longer(self):
        usual = self.pacing(knowledge_ids=[901, 902])
        with self.fixture_db() as conn:
            for sid in self.students:
                conn.execute("INSERT INTO student_knowledge (student_id,knowledge_id,state,evidence) VALUES (%s,901,'needs_support','前测')",
                             (sid,))
        harder = self.pacing(knowledge_ids=[901, 902])
        self.assertGreater(harder['minutes'], usual['minutes'])
        self.assertEqual(harder['points'][0]['why'], ['不少学生还没掌握'])
        self.assertEqual(harder['recommended'], [])          # ticked points are never replaced

    def test_bad_requests_are_refused_in_words(self):
        self.assertIn('授课时长', self.pacing(400, teaching_options={**OPTIONS, 'duration': 0})['error'])
        self.assertIn('知识点格式', self.pacing(400, knowledge_ids='901')['error'])
        other = self.client.post('/api/courses', json={'name': '高中物理', 'stage': '高中'}).get_json()['course']['id']
        klass = self.client.post(f'/api/courses/{other}/classes', json={'name': '一班'}).get_json()['class']['id']
        self.assertIn('不属于这门课', self.pacing(400, audience=f'class:{klass}', knowledge_ids=[901])['error'])

if __name__ == '__main__':
    unittest.main()
