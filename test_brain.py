import os
from smart_cell.llm import build_brain

# Mock environment to test brain building
os.environ["OPENAI_API_KEY"] = "sk-test-key"
os.environ["OPENAI_BASE_URL"] = "https://api.freellm.example.com/v1"
os.environ["SMART_CELL_MODEL"] = "gpt-4o"

brain = build_brain(driver="openai")
print(f"Driver: {brain.driver_name}, Model: {brain.model}, Base URL: {brain.base_url}")
