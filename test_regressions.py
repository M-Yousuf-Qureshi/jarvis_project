"""Offline regressions: python -m unittest test_regressions -v"""
import unittest
from unittest.mock import Mock, patch

import main
from modules import email_tasks, stt_engine, web_tasks, system_tasks
from modules.command_text import normalize_command


class CommandRegressions(unittest.TestCase):
    def test_pasted_quotes_and_typos(self):
        self.assertEqual(normalize_command('“send meesgae to wathsap”'), 'send message to whatsapp')
        self.assertEqual(main._cleanup_sender('mark all emails from linkedin as read”'), 'linkedin')

    def test_local_date(self):
        self.assertIn('Today is', system_tasks.process_system_command('what is the date'))

    def test_music_target(self):
        self.assertEqual(web_tasks._extract_song('play music in youtube'), '')
        self.assertEqual(web_tasks._extract_song('play look what you made me do on youtube'), 'look what you made me do')

    def test_unicode_sender(self):
        mail = Mock()
        mail.uid.return_value = ('OK', [b'1 2'])
        self.assertEqual(email_tasks._unread_uids(mail, 'علی'), [b'1', b'2'])
        self.assertEqual(mail.literal, 'علی'.encode('utf-8'))
        self.assertIn('UTF-8', mail.uid.call_args.args)

    def test_search_failure_not_empty_inbox(self):
        mail = Mock()
        mail.uid.return_value = ('NO', [b'bad search'])
        with self.assertRaises(RuntimeError):
            email_tasks._unread_uids(mail, 'linkedin')

    def test_microphone_available_after_typed_input(self):
        with patch.object(stt_engine, "_last_typed", True), patch.object(stt_engine, "_pop_typed", return_value=None), patch.object(stt_engine.sr, "Microphone"), patch.object(stt_engine, "_recognizer") as recognizer:
            recognizer.recognize_google.return_value = "skip"
            self.assertEqual(stt_engine.take_command(start_timeout=20), "skip")
            recognizer.listen.assert_called_once()
            self.assertFalse(stt_engine.last_input_was_typed())

    def test_prompt_accepts_queued_text_without_microphone(self):
        with patch.object(stt_engine, "_typed") as typed, patch.object(stt_engine.sr, "Microphone") as mic:
            typed.get_nowait.return_value = "skip"
            self.assertEqual(stt_engine.take_command(start_timeout=20), "skip")
            mic.assert_not_called()
            self.assertTrue(stt_engine.last_input_was_typed())

    def test_typed_command_does_not_wake_background_voice(self):
        with patch.object(stt_engine, 'take_command', return_value='show my contacts'), patch.object(stt_engine, '_last_typed', True):
            self.assertEqual(stt_engine.listen_for_command(), 'show my contacts')
            self.assertFalse(stt_engine._followup_pending)
            self.assertEqual(stt_engine._awake_until, 0)

    def test_quit_during_email_never_sends(self):
        with patch.object(main, 'take_command', return_value='stop and quit'), patch.object(main, 'speak'), patch.object(main, 'resolve_recipient', return_value='test@example.com'), patch.object(main, 'submit_typed_command') as queued, patch.object(main, 'send_email') as send:
            main.handle_email_flow('send email to myself')
            send.assert_not_called()
            queued.assert_called_once_with('stop and quit')

    def test_cancel_during_email_never_sends(self):
        with patch.object(main, 'take_command', return_value='cancel'), patch.object(main, 'speak'), patch.object(main, 'resolve_recipient', return_value='test@example.com'), patch.object(main, 'send_email') as send:
            main.handle_email_flow('send email to myself')
            send.assert_not_called()

    def test_new_command_leaves_inbox(self):
        with patch.object(main, 'take_command', return_value='current weather in isb'), patch.object(main, 'speak'), patch.object(main, 'submit_typed_command') as queued:
            with self.assertRaises(main.TaskInterrupted):
                main.get_valid_input('What would you like to do?')
            queued.assert_called_once_with('current weather in isb')

    def test_delete_request_does_not_open_inbox(self):
        self.assertEqual(main._extra_route('delete the older email from my inbox'), 'email_delete')

    def test_ai_fallback_does_not_execute_model_actions(self):
        from modules import ai_engine
        response = Mock(function_calls=[Mock(name="send_whatsapp_message")])
        with patch.object(ai_engine, "chat_session", Mock()), patch.object(ai_engine, "_send_with_retry", return_value=response):
            self.assertIn("No action was taken", ai_engine.ask_gemini("zohar?"))

    def test_reported_phrases_use_local_routes(self):
        for text, route in (("zohar ?", "prayer"), ("perfom some addition", "arithmetic"),
                            ("remove all them form shopping list", "list_removal")):
            self.assertEqual(main._extra_route(normalize_command(text)), route)
        self.assertEqual(system_tasks.process_system_command(normalize_command(
            "tell me about the current specfication of my laptop")).split()[0], "Your")
        self.assertEqual(main.calculate("7 + 7 =?"), "The answer is 14.")
        self.assertEqual(main.calculate("twelve plus seven"), "The answer is 19.")

    def test_linkedin_search_filters_from_reported_phrases(self):
        from urllib.parse import parse_qs, urlsplit
        with patch.object(web_tasks.webbrowser, "open", return_value=True) as browser:
            for query in ("search recently internship and jobs in islamabad through linkedin app",
                          "search in linkedin application a recent internship and jobs in islamabad"):
                self.assertIsNone(main._extra_route(query))
                self.assertIsNone(system_tasks.process_system_command(query))
                self.assertIn("Islamabad", web_tasks.process_web_command(query))
                url = urlsplit(browser.call_args.args[0])
                self.assertEqual(url.netloc, "www.linkedin.com")
                self.assertEqual(url.path, "/jobs/search/")
                self.assertEqual(parse_qs(url.query), {"location": ["Islamabad"], "f_TPR": ["r604800"]})

            web_tasks.process_web_command("find software engineering internships in Islamabad on LinkedIn")
            filters = parse_qs(urlsplit(browser.call_args.args[0]).query)
            self.assertEqual(filters, {"keywords": ["software engineering"], "location": ["Islamabad"], "f_JT": ["I"]})

    def test_spaced_and_repeated_site_names(self):
        with patch.object(web_tasks.webbrowser, "open", return_value=True) as browser:
            for query, url in (("open chat gpt", "https://chatgpt.com/"),
                               ("open app chat gpt", "https://chatgpt.com/"),
                               ("open linkedin open linkedin", "https://www.linkedin.com/")):
                self.assertTrue(web_tasks.process_web_command(query))
                browser.assert_called_with(url)

    def test_linkedin_account_action_handoff_does_not_click(self):
        with patch.object(web_tasks.webbrowser, "open") as browser, patch.object(web_tasks.pyautogui, "click") as click:
            self.assertIn("Easy Apply", web_tasks.process_web_command("apply this job for me"))
            self.assertIn("Use Like", web_tasks.process_web_command("like this post"))
            self.assertIn("draft a comment", web_tasks.process_web_command("comment in this current post"))
            browser.assert_not_called()
            click.assert_not_called()

    def test_browser_routes(self):
        with patch.object(web_tasks.webbrowser, "open", return_value=True) as browser:
            for query, domain in (("open chatgpt", "chatgpt.com"), ("open linkdein", "linkedin.com"),
                                  ("search any research article according to artificial intelligence", "scholar.google.com"),
                                  ("current situation in pakistan", "news.google.com")):
                self.assertTrue(web_tasks.process_web_command(normalize_command(query)))
                self.assertIn(domain, browser.call_args.args[0])

    def test_shopping_list_operations_require_confirmation(self):
        with patch.object(system_tasks, "_load_json", return_value={"shopping": ["milk"]}), patch.object(system_tasks, "_save_json") as save:
            system_tasks.process_todo_command("clear shopping list")
            system_tasks.remove_from_list("remove all them form shopping list")
            save.assert_not_called()
            system_tasks.remove_from_list("remove all them form shopping list", confirmed=True)
            self.assertEqual(save.call_args.args[1]["shopping"], [])
            self.assertIn("Added milk", system_tasks.process_todo_command("add milk into my shopping list"))

    def test_list_confirmation_rejects_typed_yes(self):
        with patch.object(main, "take_command", side_effect=["yes", "no"]), patch.object(main, "last_input_was_typed", return_value=True), patch.object(main, "speak"):
            self.assertEqual(main.get_valid_input("Confirm list removal", spoken_confirmation=True), "no")

    def test_retry_backoff(self):
        from modules import ai_engine
        error = Exception('503 UNAVAILABLE')
        request = Mock(side_effect=[error, 'ok'])
        with patch.object(ai_engine.time, 'sleep') as sleep:
            self.assertEqual(ai_engine._request_with_retry(request), 'ok')
            self.assertEqual([call.args[0] for call in sleep.call_args_list], [0.5])

    def test_repeated_overload_stops_after_one_retry(self):
        from modules import ai_engine
        request = Mock(side_effect=Exception("503 UNAVAILABLE"))
        with patch.object(ai_engine.time, "sleep"):
            with self.assertRaisesRegex(Exception, "503"):
                ai_engine._request_with_retry(request)
        self.assertEqual(request.call_count, 2)

    def test_reported_day_and_briefing_stay_local(self):
        self.assertIn("Today is", system_tasks.process_system_command("what is the day today"))
        self.assertEqual(main._extra_route("give me a morning breakfast briefing"), "briefing")

    def test_send_it_to_is_a_recipient_reply(self):
        with patch.object(main, "take_command", return_value="send it to myself"), patch.object(main, "speak"):
            self.assertEqual(main.get_valid_input("Who would you like to send a WhatsApp message to?"),
                             "send it to myself")

    def test_local_time_variants(self):
        for query in ('what is the time', 'and what is the time', "what's the time", 'tell me the time'):
            self.assertIn('The time is', system_tasks.process_system_command(query))
        self.assertIsNone(system_tasks.process_system_command('what time is fajr'))

    def test_linkedin_cleanup_alias(self):
        self.assertEqual(main._cleanup_sender('mark all the LinkedIn jobs alert email read'), 'linkedin')
        self.assertEqual(main._cleanup_sender('mark all job alerts as read'), 'job alerts')

    def test_daily_quota_does_not_retry_and_blocks_next_call(self):
        from modules import ai_engine
        error = Exception("429 RESOURCE_EXHAUSTED requests per day limit exceeded 'retryDelay': '38515s'")
        request = Mock(side_effect=error)
        with patch.object(ai_engine, '_quota_until', 0), patch.object(ai_engine.time, 'sleep') as sleep:
            with self.assertRaises(ai_engine.GeminiQuotaError):
                ai_engine._request_with_retry(request)
            with self.assertRaises(ai_engine.GeminiQuotaError):
                ai_engine._request_with_retry(request)
            request.assert_called_once()
            sleep.assert_not_called()

    def test_quota_cooldown_expires(self):
        from modules import ai_engine
        with patch.object(ai_engine, '_quota_until', 10), patch.object(ai_engine.time, 'monotonic', return_value=11):
            self.assertEqual(ai_engine._request_with_retry(lambda: 'ok'), 'ok')

    def test_wake_only_survives_unclear_followup(self):
        with patch.object(stt_engine, '_awake_until', 0), patch.object(stt_engine, '_followup_pending', False), patch.object(stt_engine, '_last_typed', False), patch.object(stt_engine, '_say'), patch.object(stt_engine, 'take_command', side_effect=['jarvis', 'none', 'show my contacts']):
            self.assertEqual(stt_engine.listen_for_command(), 'none')
            self.assertEqual(stt_engine.listen_for_command(), 'show my contacts')

    def test_previous_delete_stays_local(self):
        self.assertEqual(main._extra_route('delete previous'), 'email_delete')

    def test_reported_typos_route_locally(self):
        self.assertEqual(normalize_command('send eamil'), 'send email')
        self.assertEqual(normalize_command('close yotube'), 'close youtube')
        self.assertEqual(main._extra_route(normalize_command('summerise the research artical')), 'summarize')
        self.assertEqual(main._extra_route(normalize_command('perfrom addition')), 'arithmetic')
        self.assertEqual(main._extra_route(normalize_command('send pdf througth email')), 'document')

    def test_offline_arithmetic_and_validation(self):
        from modules.arithmetic import calculate
        self.assertEqual(calculate('calculate 5 plus 5'), 'The answer is 10.')
        self.assertEqual(calculate('add 2 and 3'), 'The answer is 5.')
        self.assertEqual(calculate('10 divided by (2 plus 3)'), 'The answer is 2.')
        for expression in ('__import__("os")', '2 ** 1000000', '1 / 0'):
            with self.assertRaises((ValueError, ZeroDivisionError)):
                calculate(expression)

    def test_app_command_interrupts_recipient_prompt(self):
        with patch.object(main, 'take_command', return_value='close whatsapp tab'), patch.object(main, 'speak'), patch.object(main, 'submit_typed_command') as queued:
            with self.assertRaises(main.TaskInterrupted):
                main.get_valid_input('Who would you like to send a WhatsApp message to?')
            queued.assert_called_once_with('close whatsapp tab')

    def test_smalltalk_without_cloud(self):
        with patch.object(main, '_ask_gemini_raw') as cloud:
            self.assertIn('ready to help', main.ask_gemini('how are you ?'))
            cloud.assert_not_called()

    def test_close_typo_and_abbreviation(self):
        with patch.object(system_tasks, 'focus_and_close_tab') as close:
            self.assertIn('Closing', system_tasks.process_system_command(normalize_command('close yotube')))
            close.assert_called_once()
        self.assertIn('full app name', system_tasks.process_system_command('close w'))

    def test_task_prompts_are_logged_in_hud(self):
        import gui
        hud = Mock()
        with patch.object(gui, 'speak') as speak:
            gui.JarvisArcHUD.speak_task(hud, 'Who is the recipient?')
            hud.after.assert_any_call(0, hud.log, '[JARVIS]: Who is the recipient?')
            speak.assert_called_once_with('Who is the recipient?')

    def test_isb_weather(self):
        with patch.object(web_tasks.requests, 'get') as get:
            get.return_value.status_code = 200
            get.return_value.json.return_value = {'current_condition': [{'temp_C': '25', 'weatherDesc': [{'value': 'Clear'}]}]}
            self.assertIn('Islamabad', web_tasks.get_weather_info('current weather in isb'))


if __name__ == '__main__':
    unittest.main()
