import os

# Some modules build an OpenAI client at import time, which refuses to start
# without a key. No test calls the API, so a placeholder is enough; a real key
# already in the environment is left alone.
os.environ.setdefault("OPENAI_API_KEY", "sk-test-placeholder")
