"""Run a browser-use agent with Gemini inside Docker."""

import asyncio
import os
import sys

from dotenv import load_dotenv

from browser_use import Agent, BrowserSession, ChatGoogle

load_dotenv()


async def main():
	api_key = os.getenv('GOOGLE_API_KEY')
	if not api_key or api_key == 'your_google_api_key_here':
		print('Error: Set GOOGLE_API_KEY in .env file')
		sys.exit(1)

	task = ' '.join(sys.argv[1:]) if len(sys.argv) > 1 else 'Go to google.com and search for "browser-use"'

	llm = ChatGoogle(
		model='gemini-2.5-flash',
		api_key=api_key,
	)

	browser_session = BrowserSession(
		headless=True,
		executable_path='/usr/bin/brave-browser',
		enable_default_extensions=False,
	)

	agent = Agent(
		llm=llm,
		task=task,
		browser_session=browser_session,
	)

	result = await agent.run()
	print(f'\nResult: {result}')


if __name__ == '__main__':
	asyncio.run(main())
