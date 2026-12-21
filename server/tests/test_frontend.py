"""Execute real frontend scripts with controlled async responses, using Node's built-in VM."""
from pathlib import Path
import shutil
import subprocess
import unittest


@unittest.skipUnless(shutil.which('node'), 'Frontend regressions require Node.js')
class FrontendTests(unittest.TestCase):
    def run_case(self, name):
        result = subprocess.run(['node', str(Path(__file__).with_name('frontend_regressions.cjs')), name],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_an_agent_switch_is_saved_alone_and_goes_back_when_saving_fails(self):
        self.run_case('agentSwitchesSaveAndRevert')

    def test_the_agent_trace_lists_every_step_and_counts_model_calls(self):
        self.run_case('agentTraceListsEveryStep')

    def test_grading_shows_what_the_agent_did(self):
        self.run_case('gradingShowsWhatTheAgentDid')

    def test_a_reopened_lecture_shows_and_marks_its_newest_version(self):
        self.run_case('reopenedLectureShowsItsNewestVersion')

    def test_review_items_tick_one_at_a_time(self):
        self.run_case('reviewItemsTickOneAtATime')

    def test_a_delayed_evaluation_save_does_not_update_the_next_lecture(self):
        self.run_case('lectureEvaluationStaysWithItsLecture')

    def test_lecture_bookmarks_are_exclusive_and_close_on_lecture_change(self):
        self.run_case('lectureBookmarksRevealOnlyOneSection')

    def test_lesson_page_ticks_whole_chapters_and_saves_when_generating(self):
        self.run_case('lessonPageTicksWholeChaptersAndSavesWhenGenerating')

    def test_lesson_audience_and_lecture_target_stay_the_same(self):
        self.run_case('lessonAudienceFollowsTheLectureTarget')

    def test_new_lesson_starts_with_recommended_points_and_keeps_the_teachers_ticks(self):
        self.run_case('newLessonStartsWithRecommendedPoints')

    def test_changing_page_does_not_play_entry_animations_again(self):
        self.run_case('pageChangeDoesNotReplayEntryAnimations')

    def test_only_a_changed_passage_choice_is_sent_with_the_job(self):
        self.run_case('retrievalChoiceTravelsOnlyWhenChanged')

    def test_anchored_choice_covers_only_the_passages_and_warns_over_budget(self):
        self.run_case('anchoredChoiceCoversOnlyPassages')

    def test_the_learner_agents_picks_join_the_passages_with_their_reasons(self):
        self.run_case('learnerAgentPicksJoinTheSelection')

    def test_quick_start_sends_the_points_the_teacher_confirmed(self):
        self.run_case('quickStartSendsTheConfirmedPoints')

    def test_markdown_keeps_lists_on_the_correct_side_of_formulas(self):
        self.run_case('markdownOrder')

    def test_markdown_renders_formulas_tables_and_figures_without_misreading_money(self):
        self.run_case('richMarkdown')

    def test_submission_carries_writing_mode_and_format_with_safe_defaults(self):
        self.run_case('submissionCarriesPipelineChoices')

    def test_markdown_keeps_other_fence_markers_inside_formula_text(self):
        self.run_case('markdownFenceContent')

    def test_slow_image_response_cannot_replace_the_current_upload_preview(self):
        self.run_case('imagePreviewOrder')

    def test_background_jobs_panel_clears_after_the_last_task(self):
        self.run_case('jobsPanelClearsAfterLastTask')

    def test_teacher_can_stop_a_running_lecture_from_the_progress_panel(self):
        self.run_case('teacherStopsWritingLecture')

    def test_accepted_job_is_watched_even_if_history_refresh_fails(self):
        self.run_case('acceptedJobSurvivesHistoryFailure')

    def test_slow_upload_response_cannot_replace_newer_document_text(self):
        self.run_case('uploadPreviewOrder')

    def test_automatic_length_stays_blank_when_restoring_saved_lectures(self):
        self.run_case('automaticLengthRemainsOptional')

    def test_background_completion_preserves_the_teachers_current_page(self):
        self.run_case('backgroundCompletionPreservesPage')

    def test_refreshing_images_preserves_live_choices_and_survives_failure(self):
        self.run_case('refreshingImagesKeepsLiveSelection')

    def test_workbench_offers_the_current_class_and_submits_a_class_target(self):
        self.run_case('classTargetFollowsScope')

    def test_student_edit_opens_from_the_roster_and_keeps_its_base_revision(self):
        self.run_case('studentEditKeepsItsBaseRevision')

    def test_knowledge_review_merges_rows_and_confirms_the_edited_draft(self):
        self.run_case('knowledgeReviewMergesAndConfirms')

    def test_duplicates_open_after_the_check_ticked_as_flagged_and_send_each_decision(self):
        self.run_case('duplicatesOpenAfterTheCheckAndSendEachDecision')

    def test_tour_card_stays_beside_the_lit_area_and_inside_the_window(self):
        self.run_case('tourCardPlacement')

    def test_course_and_class_choice_is_kept_by_the_server(self):
        self.run_case('scopeChoiceKeptByServer')

    def test_column_lines_keep_their_limits_and_every_page_column_follows_them(self):
        self.run_case('splittersKeepLimits')
