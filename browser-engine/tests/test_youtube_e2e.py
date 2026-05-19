"""
End-to-End Test: Open Google -> Search YouTube -> Play a Video
Uses browser-use with Google Gemini as the LLM driver.
"""

import asyncio
import logging
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv

load_dotenv()

from browser_use import Agent, BrowserProfile, BrowserSession
from browser_use.llm import ChatGoogle

# Configure logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)


async def run_youtube_e2e_test():
	"""
	Test Flow:
	  Step 1: Open Google.com
	  Step 2: Type 'YouTube' in the search bar and search
	  Step 3: Click on YouTube.com from results
	  Step 4: Search for a video on YouTube
	  Step 5: Click and play a video
	  Step 6: Confirm video is playing
	"""
	start_time = time.time()
	step_reports = []

	def log_step(step_num: int, action: str, status: str, details: str = ''):
		elapsed = time.time() - start_time
		entry = {
			'step': step_num,
			'action': action,
			'status': status,
			'details': details,
			'elapsed_seconds': round(elapsed, 2),
		}
		step_reports.append(entry)
		logger.info(f"STEP {step_num} | {action} | {status} | {details} | {elapsed:.2f}s")

	log_step(0, 'Initialize', 'STARTING', 'Setting up browser and LLM')

	# Use Google Gemini Flash (fast, capable, and we have the API key)
	llm = ChatGoogle(model='gemini-2.0-flash')

	# Configure browser - headless with display for VNC viewing
	profile = BrowserProfile(
		executable_path=os.environ.get('BROWSER_USE_EXECUTABLE_PATH', '/snap/bin/chromium'),
		headless=False,
		disable_security=True,
		extra_chromium_args=[
			'--no-sandbox',
			'--disable-gpu',
			'--autoplay-policy=no-user-gesture-required',
		],
	)

	session = BrowserSession(browser_profile=profile)

	task = """
	Follow these steps exactly:
	1. Go to google.com
	2. In the Google search bar, type 'YouTube' and press Enter to search
	3. Click on the YouTube.com link from the search results to go to YouTube
	4. Once on YouTube, search for 'never gonna give you up rick astley' in the YouTube search bar
	5. Click on the first video result to play it
	6. Wait 5 seconds for the video to start playing
	7. Report back: confirm the video title, whether it is playing, and the current URL
	"""

	log_step(1, 'Create Agent', 'IN_PROGRESS', 'Creating browser-use agent with task')

	agent = Agent(
		task=task,
		llm=llm,
		browser_session=session,
		max_actions_per_step=4,
		max_steps=25,
	)

	log_step(2, 'Run Agent', 'IN_PROGRESS', 'Starting agent execution')

	try:
		history = await agent.run()

		log_step(3, 'Agent Complete', 'SUCCESS', f'Agent finished in {len(history.history)} steps')

		# Analyze the result
		final_result = history.final_result()
		is_done = history.is_done()
		errors = history.errors()
		action_names = history.action_names()

		log_step(4, 'Analyze Results', 'COMPLETE', f'Done: {is_done}, Errors: {len(errors)}, Actions: {len(action_names)}')

		# Build the full report
		print('\n' + '=' * 80)
		print('  END-TO-END TEST REPORT: Google -> YouTube -> Play Video')
		print('=' * 80)

		print(f'\n  Total Duration: {time.time() - start_time:.2f} seconds')
		print(f'  Total Agent Steps: {len(history.history)}')
		print(f'  Task Completed: {is_done}')
		print(f'  Total Errors: {len(errors)}')

		print('\n--- STEP-BY-STEP EXECUTION LOG ---')
		for report in step_reports:
			print(f"  [{report['elapsed_seconds']:>7.2f}s] Step {report['step']}: {report['action']} -> {report['status']}")
			if report['details']:
				print(f"           {report['details']}")

		print('\n--- AGENT ACTION HISTORY ---')
		for i, step in enumerate(history.history):
			print(f'\n  Agent Step {i + 1}:')
			if step.model_output:
				actions = step.model_output.actions
				for action in actions:
					print(f'    Action: {action}')
			if step.result:
				for result in step.result:
					if result.error:
						print(f'    ERROR: {result.error}')
					if result.extracted_content:
						print(f'    Content: {result.extracted_content}')

		print('\n--- ACTIONS PERFORMED ---')
		for i, name in enumerate(action_names):
			print(f'  {i + 1}. {name}')

		if errors:
			print('\n--- ERRORS ENCOUNTERED ---')
			for i, err in enumerate(errors):
				print(f'  Error {i + 1}: {err}')

		print('\n--- FINAL RESULT ---')
		print(f'  {final_result}')

		print('\n--- URLS VISITED ---')
		for step in history.history:
			if step.state and step.state.url:
				print(f'  {step.state.url}')

		print('\n' + '=' * 80)

		# Determine pass/fail
		if is_done and final_result:
			print('  TEST RESULT: PASS')
		else:
			print('  TEST RESULT: FAIL')
			if not is_done:
				print('  Reason: Agent did not complete the task')
			if not final_result:
				print('  Reason: No final result reported')

		print('=' * 80 + '\n')

		return history

	except Exception as e:
		log_step(99, 'ERROR', 'FAILED', str(e))
		logger.error(f'Test failed with exception: {e}', exc_info=True)
		raise
	finally:
		await session.close()


if __name__ == '__main__':
	asyncio.run(run_youtube_e2e_test())
