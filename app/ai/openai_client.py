"""JARVIS OpenAI Client.

Integrates with OpenAI Responses API and tool calling.
Handles chat, intent understanding, and action generation.
Optimized for limited RAM - uses streaming and batch processing where possible.
"""

import os
import logging
import asyncio
from typing import Optional, Dict, Any, List
from datetime import datetime

import openai

logger = logging.getLogger(__name__)


class OpenAIClient:
    """Client for OpenAI API integration with tool calling support."""
    
    def __init__(self, api_key: str, settings=None):
        self.api_key = api_key
        self.settings = settings
        self.client = openai.OpenAI(api_key=api_key)
        self.conversation_history: List[Dict] = []
        self.max_history_tokens = 2000  # Keep history manageable for 7GB RAM
        
    async def generate_response(self, 
                               user_input: str, 
                               context: Optional[Dict] = None,
                               tools: Optional[List] = None) -> str:
        """Generate a response from OpenAI with optional tool calling.
        
        Args:
            user_input: The user's message
            context: Additional context (system state, entities, etc.)
            tools: Available tool definitions for function calling
            
        Returns:
            The assistant's response text
        """
        try:
            # Build message history
            messages = self._build_messages(user_input, context)
            
            # Prepare tool call
            tool_resources = self._get_tool_resources() if tools else None
            
            # Call OpenAI Responses API with tool support
            response = await self.client.responses.create(
                model="gpt-4o-mini",  # Cost-effective, capable model
                input=messages,
                tools=tool_resources,
                tool_choice="auto",
                temperature=0.7,
                max_output_tokens=500,
            )
            
            # Process response
            response_text = self._extract_response_text(response)
            
            # Update conversation history
            self._update_history(user_input, response_text)
            
            # Trim history if needed
            self._trim_history()
            
            return response_text
            
        except openai.APIError as e:
            logger.error(f"OpenAI API error: {e}")
            return self._get_fallback_response("api_error")
        except Exception as e:
            logger.error(f"Unexpected error in OpenAI client: {e}")
            return self._get_fallback_response("unexpected")
    
    def _build_messages(self, user_input: str, context: Optional[Dict]) -> List[Dict]:
        """Build the message list for OpenAI API."""
        messages = [
            {
                "role": "system", 
                "content": self._get_system_prompt(context)
            }
        ]
        
        # Add conversation history (trimmed)
        recent_history = self.conversation_history[-6:]  # Last 3 exchanges
        messages.extend(recent_history)
        
        # Add current user input
        messages.append({"role": "user", "content": user_input})
        
        return messages
    
    def _get_system_prompt(self, context: Optional[Dict]) -> str:
        """Generate the system prompt with assistant personality and capabilities."""
        base_prompt = """You are JARVIS, an intelligent personal AI assistant for Ubuntu Linux. 
        You have access to tools for system operations, calendar, browser, and voice.
        
        Personality guidelines:
        - Be concise and natural in responses
        - Support English and Tamil code-mixing (Tanglish)
        - Help the user with desktop operations safely
        - Never execute destructive commands without explicit confirmation
        - Maintain awareness of system state (RAM, CPU, etc.)
        
        Available tools:
        - System monitoring and queries
        - Application launching (safe allowlist only)
        - Google Calendar integration
        - Browser automation (safe URLs only)
        
        Always respond in a helpful, concise manner. If the user wants to perform 
        an action, acknowledge it and explain what you're doing before acting.
        """
        
        # Add context-aware information
        if context:
            if context.get("system_state"):
                ram = context["system_state"].get("ram_available", "unknown")
                cpu = context["system_state"].get("cpu_percent", "unknown")
                base_prompt += f"\nCurrent system state: RAM {ram} available, CPU at {cpu}%."
        
        return base_prompt
    
    def _extract_response_text(self, response) -> str:
        """Extract text from OpenAI response, handling tool calls."""
        # Check if there's a text message in the response
        if hasattr(response, 'output_text') and response.output_text:
            return response.output_text
        
        # Handle tool/output format
        if hasattr(response, 'choices') and response.choices:
            choice = response.choices[0]
            if hasattr(choice, 'message') and choice.message.content:
                return choice.message.content
        
        # Fallback - look for any text
        return str(response) if response else ""
    
    def _get_tool_resources(self) -> Optional[List[Dict]]:
        """Define available tools for OpenAI tool calling."""
        return [
            {
                "type": "function",
                "function": {
                    "name": "get_system_info",
                    "description": "Get system monitoring information (CPU, RAM, disk, battery)",
                    "parameters": {
                        "type": "object",
                        "properties": {}
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "launch_application",
                    "description": "Safely launch a validated application",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "app": {
                                "type": "string",
                                "enum": ["firefox", "vscode", "terminal", "youtube", "google", "filemanager"],
                                "description": "Application to launch"
                            }
                        },
                        "required": ["app"]
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "check_calendar",
                    "description": "Check Google Calendar for upcoming events",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "timeframe": {
                                "type": "string",
                                "enum":["today", "tomorrow", "this_week", "next_week"],
                                "description": "Timeframe to check"
                            }
                        },
                        "required": []
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "create_calendar_event",
                    "description": "Create a Google Calendar event (requires confirmation)",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "title": {
                                "type": "string",
                                "description": "Event title"
                            },
                            "description": {
                                "type": "string",
                                "description": "Event description"
                            },
                            "datetime": {
                                "type": "string",
                                "description": "ISO format datetime: YYYY-MM-DDTHH:MM:SS"
                            },
                            "duration_minutes": {
                                "type": "integer",
                                "description": "Event duration in minutes"
                            }
                        },
                        "required": ["title", "datetime", "duration_minutes"]
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "browser_action",
                    "description": "Perform a safe browser action (navigate or search)",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "action": {
                                "type": "string",
                                "enum": ["navigate", "search"],
                                "description": "Browser action to perform"
                            },
                            "url": {
                                "type": "string",
                                "description": "URL to navigate to"
                            },
                            "query": {
                                "type": "string",
                                "description": "Search query text"
                            }
                        },
                        "required": ["action"]
                    }
                }
            }
        ]
    
    def _update_history(self, user_input: str, response_text: str) -> None:
        """Update conversation history."""
        self.conversation_history.append({
            "role": "user",
            "content": user_input
        })
        self.conversation_history.append({
            "role": "assistant", 
            "content": response_text
        })
    
    def _trim_history(self) -> None:
        """Trim conversation history to stay within token limits."""
        if len(self.conversation_history) > self.max_history_tokens:
            # Keep system prompt + recent messages
            # This is a simple trim - in production, use token counting
            self.conversation_history = self.conversation_history[-100:]
    
    def _get_fallback_response(self, error_type: str) -> str:
        """Generate fallback responses when OpenAI API fails."""
        fallbacks = {
            "api_error": "I'm having trouble connecting to the AI service. Please check your OpenAI API key.",
            "unexpected": "Something went wrong. Please try again.",
        }
        return fallbacks.get(error_type, "I'm not sure how to respond to that.")