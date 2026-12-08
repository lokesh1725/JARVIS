"""JARVIS FastAPI Application Entry Point.

Provides REST API endpoints for the JARVIS frontend and external clients.
"""

import uvicorn
import logging
import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

from app.core.config import settings
from app.ai.openai_client import OpenAIClient

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelman)s - %(message)s"
)
logger = logging.getLogger(__name__)


def main():
    """Run the JARVIS FastAPI server."""
    # Validate OpenAI configuration
    if not settings.is_configured():
        logger.error("OpenAI API key not configured. Set OPENAI_API_KEY in .env")
        return
    
    # Initialize OpenAI client
    ai_client = OpenAIClient(settings.openai_api_key)
    
    logger.info(f"Starting JARVIS API server on {settings.google_redirect_uri}")
    logger.info(f"Assistant: {settings.assistant_name}")
    logger.info(f"Wake word: {settings.wake_word}")
    
    uvicorn.run(
        "app.api.main:app",
        host="0.0.0.0",
        port=8000,
        reload=True,
        log_level="info"
    )


# FastAPI app instance
from fastapi import FastAPI
app = FastAPI(title="JARVIS AI Assistant", version="0.1.0")


@app.get("/")
async def root():
    """Root endpoint."""
    return {"message": f"JARVIS {settings.assistant_name} is running", "status": "online"}


@app.get("/health")
async def health_check():
    """Health check endpoint."""
    return {"status": "healthy", "ai_configured": settings.is_configured()}


@app.post("/chat")
async def chat_endpoint(user_input: str):
    """Chat endpoint for user interaction."""
    try:
        from app.core.intent_handler import IntentHandler
        
        # Handle the user input through intent classification
        intent_handler = IntentHandler(settings)
        intent, entities = intent_handler.classify_intent(user_input)
        
        # Generate AI response
        response = await ai_client.generate_response(
            user_input, 
            context={"system_state": None},  # Will be populated later
            tools=None  # Tools set based on intent
        )
        
        return {
            "intent": intent,
            "entities": entities,
            "response": response
        }
    except Exception as e:
        logger.error(f"Chat endpoint error: {e}")
        return {"error": str(e), "response": "Sorry, I encountered an error processing your request."}


if __name__ == "__main__":
    main()