"""
Configuration settings for the image scraping service
"""
import os
from dataclasses import dataclass, field
from typing import List, Dict, Any


@dataclass
class ScrapingConfig:
    """Scraping configuration"""
    max_concurrent_requests: int = 10
    request_delay: float = 1.0
    request_timeout: int = 30
    max_retries: int = 3
    user_agents: List[str] = field(default_factory=lambda: [
        'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
        'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
        'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
        'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:109.0) Gecko/20100101 Firefox/121.0',
        'Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:109.0) Gecko/20100101 Firefox/121.0',
        'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Edge/120.0.0.0 Safari/537.36'
    ])

@dataclass
class AIConfig:
    """AI/OpenAI configuration"""
    openai_api_key: str = os.getenv('OPENAI_API_KEY', '')
    model: str = "gpt-3.5-turbo"
    max_tokens: int = 500
    temperature: float = 0.1
    enabled: bool = bool(os.getenv('OPENAI_API_KEY', ''))

@dataclass
class QueueConfig:
    """Queue configuration"""
    max_size: int = 1000
    worker_count: int = 5
    batch_size: int = 10

@dataclass
class AppConfig:
    """Main application configuration"""
    scraping: ScrapingConfig = field(default_factory=ScrapingConfig)
    queue: QueueConfig = field(default_factory=QueueConfig)
    ai: AIConfig = field(default_factory=AIConfig)
    log_level: str = os.getenv('LOG_LEVEL', 'INFO')
    debug: bool = os.getenv('DEBUG', 'False').lower() == 'true'

# Global configuration instance
config = AppConfig()
