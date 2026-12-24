from bs4 import BeautifulSoup
from openai import OpenAI
from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from rate_limit import enforce_rate_limit
from safe_fetch import FetchError, fetch_page

# REMOVED: from dotenv import load_dotenv
# REMOVED: load_dotenv() - This is not needed in Render as it uses environment variables directly.

# Initialize OpenAI Client (It will automatically look for OPENAI_API_KEY in the environment)
client = None
try:
    # client = OpenAI(api_key=os.environ.get("OPENAI_API_KEY")) # Explicitly use os.environ.get if needed
    client = OpenAI() # The default initialization is usually enough
except Exception as e:
    # On Render, if this fails, the OPENAI_API_KEY is missing or invalid.
    print(f"Error initializing OpenAI client: {e}")
    # We allow the app to start, but the /summarize endpoint will crash if the key is bad.


app = FastAPI(
    title="Intelligent Web Summarizer API",
    description="Backend service for scraping a URL and generating a summary using OpenAI."
)

origins = [
    "http://localhost:5173",  # Your local React development server
    "http://127.0.0.1:8000", # Your local FastAPI development server
    "https://subhasisapi.netlify.app", 
    "https://subhasiskalia.online",
    "http://103.194.228.189:3000",
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_methods=["POST"],
    allow_headers=["Content-Type"],
)

# --- Pydantic Model for Request Body ---
class SummaryRequest(BaseModel):
    url: str = Field(min_length=1, max_length=2048)


# Longest page text sent to the AI model, to keep the cost per request small
MAX_TEXT_CHARS = 30000

 
SYSTEM_PROMPT = """
You are an expert content summarizer.
Your task is to read the provided webpage text and produce a clear, concise summary.

Guidelines:
Present the summary as a single, cohesive paragraph of around 300 words.
Capture the main ideas, insights, and key facts from the text.
Use clear, factual language — avoid opinions, filler phrases, or subjective commentary.
Exclude advertisements, unrelated information, navigation menus, or repetitive content.
Maintain logical flow and coherence, ensuring the paragraph reads naturally and smoothly.
Focus only on the core content and meaning of the text.
Do not use bullet points, lists, or headings — produce one well-structured paragraph only.
"""

USER_PROMPT_PREFIX = """
Here are the contents of a website.
If it includes important information, summarize them too.
"""

def get_messages(content: str):
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": USER_PROMPT_PREFIX + content}
    ]

 
# A plain "def" so FastAPI runs the slow network calls in a worker thread
@app.post("/summarize", dependencies=[Depends(enforce_rate_limit)])
def summarize_website(request: SummaryRequest):
    url = request.url

    # 1. Fetch the page HTML
    try:
        page, charset = fetch_page(url)
    except FetchError as e:
        raise HTTPException(status_code=400, detail=str(e))

    # 2. Parse and Clean the HTML
    try:
        # Using html.parser instead of lxml just in case lxml causes issues, though both are fine
        soup = BeautifulSoup(page, "html.parser", from_encoding=charset)

        # Remove elements that are unlikely to be summary content
        for script_or_style in soup(["script", "style", "header", "footer", "nav"]):
            script_or_style.decompose()

        # Extract only the visible text
        text_only = soup.get_text(separator="\n", strip=True)
    except Exception as e:
        print(f"HTML parsing error: {e}")
        raise HTTPException(status_code=500, detail="That page could not be read.")

    if not text_only:
        raise HTTPException(status_code=400, detail="No readable text was found on that page.")

 
    # 3. Call OpenAI LLM
    try:
        llm_response = client.chat.completions.create(
            model="gpt-4o-mini", # Changed to gpt-4o-mini for efficiency/availability
            messages=get_messages(text_only[:MAX_TEXT_CHARS]),
            temperature=0.2,
            max_tokens=700,
        )
        summary_text = llm_response.choices[0].message.content

        # 4. Return the result
        return {"summary": summary_text}

    except Exception as e:
        print(f"OpenAI API Call Error: {e}")
        # Re-raise the HTTPException with a specific message
        raise HTTPException(status_code=500, detail="AI summarization failed. Please try again later.")
