"""
Event system for inter-module communication
"""
from dataclasses import dataclass
from enum import Enum
from typing import Any, Dict, Optional
from datetime import datetime
import uuid

class EventType(Enum):
    """Types of events in the system"""
    # Website parsing events
    WEBSITE_PARSE_REQUEST = "website_parse_request"
    WEBSITE_PARSED = "website_parsed"
    WEBSITE_PARSING_COMPLETE = "website_parsing_complete"
    PAGE_PARSED = "page_parsed"
    
    # Image scraping events
    IMAGE_SCRAPE_REQUEST = "image_scrape_request"
    IMAGE_FOUND = "image_found"
    IMAGE_SCRAPED = "image_scraped"
    IMAGE_SAVED = "image_saved"
    
    
    # System events
    MODULE_START = "module_start"
    MODULE_STOP = "module_stop"
    MODULE_ERROR = "module_error"
    SYSTEM_SHUTDOWN = "system_shutdown"

@dataclass
class Event:
    """Base event class"""
    id: str
    type: EventType
    timestamp: datetime
    data: Dict[str, Any]
    source_module: str
    target_module: Optional[str] = None
    
    @classmethod
    def create(cls, event_type: EventType, data: Dict[str, Any], 
               source_module: str, target_module: Optional[str] = None) -> 'Event':
        """Create a new event"""
        return cls(
            id=str(uuid.uuid4()),
            type=event_type,
            timestamp=datetime.now(),
            data=data,
            source_module=source_module,
            target_module=target_module
        )

# Specific event classes for type safety
@dataclass
class WebsiteParseRequestEvent(Event):
    """Event for requesting website parsing"""
    def __init__(self, url: str, source_module: str):
        super().__init__(
            id=str(uuid.uuid4()),
            type=EventType.WEBSITE_PARSE_REQUEST,
            timestamp=datetime.now(),
            data={"url": url},
            source_module=source_module
        )

@dataclass
class ImageScrapeRequestEvent(Event):
    """Event for requesting image scraping"""
    def __init__(self, url: str, image_urls: list, source_module: str):
        super().__init__(
            id=str(uuid.uuid4()),
            type=EventType.IMAGE_SCRAPE_REQUEST,
            timestamp=datetime.now(),
            data={"url": url, "image_urls": image_urls},
            source_module=source_module
        )

@dataclass
class ImageFoundEvent(Event):
    """Event when an image is found"""
    def __init__(self, image_url: str, page_url: str, metadata: Dict[str, Any], source_module: str):
        super().__init__(
            id=str(uuid.uuid4()),
            type=EventType.IMAGE_FOUND,
            timestamp=datetime.now(),
            data={
                "image_url": image_url,
                "page_url": page_url,
                "metadata": metadata
            },
            source_module=source_module
        )

@dataclass
class ImageSavedEvent(Event):
    """Event when an image is saved to file system"""
    def __init__(self, image_id: str, image_url: str, source_module: str):
        super().__init__(
            id=str(uuid.uuid4()),
            type=EventType.IMAGE_SAVED,
            timestamp=datetime.now(),
            data={"image_id": image_id, "image_url": image_url},
            source_module=source_module
        )

@dataclass
class WebsiteParsingCompleteEvent(Event):
    """Event when website parsing is complete"""
    def __init__(self, url: str, pages_parsed: int, images_found: int, source_module: str):
        super().__init__(
            id=str(uuid.uuid4()),
            type=EventType.WEBSITE_PARSING_COMPLETE,
            timestamp=datetime.now(),
            data={
                "url": url,
                "pages_parsed": pages_parsed,
                "images_found": images_found
            },
            source_module=source_module
        )
