"""
Main application entry point
"""
import asyncio
import logging
import signal
import sys
from typing import List
from config import config
from event_handler import event_handler
from queue_manager import queue_manager
from website_parser import website_parser
from image_scraper import image_scraper
from events import Event, EventType, WebsiteParseRequestEvent, WebsiteParsingCompleteEvent

# Configure logging
logging.basicConfig(
    level=getattr(logging, config.log_level.upper()),
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler('image_scraper.log')
    ]
)

logger = logging.getLogger(__name__)

class ImageScrapingService:
    """Main service class that orchestrates all modules"""
    
    def __init__(self):
        self.running = False
        self.modules = []
        self.parsing_complete = False
        self.current_scraping_url = None
        
    async def start(self):
        """Start the service"""
        logger.info("Starting Image Scraping Service...")
        
        try:
            # Start event handler first
            await event_handler.start()
            
            # Subscribe to completion events
            event_handler.subscribe(EventType.WEBSITE_PARSING_COMPLETE, self._handle_parsing_complete)
            
            # Start queue manager
            await queue_manager.start()
            
            # Start modules
            await website_parser.start()
            await image_scraper.start()
            
            self.running = True
            logger.info("Image Scraping Service started successfully (saving to institutions/ directory)")
            
        except Exception as e:
            logger.error(f"Failed to start service: {e}")
            await self.stop()
            raise
            
    async def stop(self):
        """Stop the service"""
        logger.info("Stopping Image Scraping Service...")
        
        self.running = False
        
        # Stop modules
        await image_scraper.stop()
        await website_parser.stop()
        
        # Stop queue manager
        await queue_manager.stop()
        
        # Stop event handler
        await event_handler.stop()
        
        logger.info("Image Scraping Service stopped")
        
    def _normalize_url(self, url: str) -> str:
        """Normalize URL by adding protocol if missing"""
        if not url:
            return url
            
        # If URL doesn't start with http:// or https://, add https://
        if not url.startswith(('http://', 'https://')):
            # Check if it looks like a domain name
            if '.' in url and not url.startswith('www.'):
                url = f"https://{url}"
            elif url.startswith('www.'):
                url = f"https://{url}"
            else:
                # If it doesn't look like a domain, assume it's a path and add https://
                url = f"https://{url}"
        
        return url

    async def _handle_parsing_complete(self, event: WebsiteParsingCompleteEvent):
        """Handle website parsing completion"""
        logger.debug(f"Received parsing complete event: {event}")
        self.parsing_complete = True
        logger.info(f"Website parsing complete: {event.data['url']} - {event.data['pages_parsed']} pages, {event.data['images_found']} images found")

    async def scrape_website(self, url: str):
        """Start scraping a website"""
        # Reset completion flag
        self.parsing_complete = False
        self.current_scraping_url = url
        
        # Normalize the URL first
        normalized_url = self._normalize_url(url)
        logger.info(f"Starting to scrape website: {normalized_url} (original: {url})")
        
        # Create website parse request event
        event = WebsiteParseRequestEvent(normalized_url, "main")
        await event_handler.publish(event)
        
    async def get_stats(self):
        """Get service statistics"""
        image_stats = await image_scraper.get_image_stats()
        queue_stats = queue_manager.get_queue_stats()
        event_stats = event_handler.get_stats()
        
        return {
            'images': image_stats,
            'queues': queue_stats,
            'events': event_stats,
            'running': self.running
        }
        
    async def run_interactive(self):
        """Run in interactive mode"""
        logger.info("Image Scraping Service - Interactive Mode")
        logger.info("Commands:")
        logger.info("  scrape <url> - Scrape a website")
        logger.info("  stats - Show statistics")
        logger.info("  quit - Exit")
        logger.info("")
        
        while self.running:
            try:
                command = input("> ").strip().lower()
                
                if command == "quit":
                    break
                elif command == "stats":
                    stats = await self.get_stats()
                    logger.info(f"Images: {stats['images']['total_images']} total")
                    logger.info(f"Size: {stats['images']['total_size_mb']} MB")
                    logger.info(f"Institutions: {len(stats['images']['institutions'])}")
                    for inst in stats['images']['institutions']:
                        logger.info(f"  - {inst['name']}: {inst['images']} images ({inst['size_mb']} MB)")
                    logger.info(f"Queues: {stats['queues']}")
                    logger.info(f"Events: {stats['events']}")
                elif command.startswith("scrape "):
                    url = command[7:].strip()
                    if url:
                        await self.scrape_website(url)
                        logger.info(f"Started scraping: {url}")
                    else:
                        logger.warning("Please provide a URL")
                else:
                    logger.warning("Unknown command")
                    
            except KeyboardInterrupt:
                break
            except Exception as e:
                logger.error(f"Error: {e}")
                
    async def run_batch(self, urls: List[str]):
        """Run in batch mode"""
        logger.info(f"Running in batch mode with {len(urls)} URLs")
        
        for url in urls:
            try:
                await self.scrape_website(url)
                # Wait a bit between websites
                await asyncio.sleep(2)
            except Exception as e:
                logger.error(f"Error scraping {url}: {e}")

async def main():
    """Main entry point"""
    service = ImageScrapingService()
    
    # Set up signal handlers
    shutdown_event = asyncio.Event()
    
    def signal_handler(signum, frame):
        logger.info(f"Received signal {signum}, shutting down...")
        shutdown_event.set()
        
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)
    
    try:
        # Start service
        await service.start()
        
        # Check command line arguments
        if len(sys.argv) > 1:
            if sys.argv[1] == "interactive":
                await service.run_interactive()
            elif sys.argv[1] == "batch":
                if len(sys.argv) > 2:
                    urls = sys.argv[2:]
                    await service.run_batch(urls)
                else:
                    logger.error("Please provide URLs for batch mode")
            else:
                # Single URL mode
                url = sys.argv[1]
                await service.scrape_website(url)
                
                # Wait for completion
                logger.info(f"Scraping {url}... Press Ctrl+C to stop")
                try:
                    # Wait for parsing to complete or user interruption
                    timeout_counter = 0
                    max_timeout = 300  # 5 minutes timeout
                    
                    while service.running and not service.parsing_complete and timeout_counter < max_timeout:
                        try:
                            # Wait for either completion or shutdown signal
                            done, pending = await asyncio.wait([
                                asyncio.create_task(asyncio.sleep(1)),
                                asyncio.create_task(shutdown_event.wait())
                            ], return_when=asyncio.FIRST_COMPLETED)
                            
                            # Cancel pending tasks
                            for task in pending:
                                task.cancel()
                            
                            # Check if shutdown was requested
                            if shutdown_event.is_set():
                                logger.info("Shutdown requested, stopping...")
                                break
                                
                            timeout_counter += 1
                        except asyncio.CancelledError:
                            break
                    
                    if service.parsing_complete:
                        logger.info(f"Scraping completed for {url}")
                        # Show final stats
                        stats = await service.get_stats()
                        logger.info(f"Final results: {stats['images']['total_images']} images saved")
                        for inst in stats['images']['institutions']:
                            logger.info(f"  - {inst['name']}: {inst['images']} images ({inst['size_mb']} MB)")
                    elif timeout_counter >= max_timeout:
                        logger.warning(f"Scraping timed out after {max_timeout} seconds")
                    else:
                        logger.info("Scraping interrupted by user")
                        
                except KeyboardInterrupt:
                    logger.info("Scraping interrupted by user")
        else:
            # Default to interactive mode
            await service.run_interactive()
            
    except Exception as e:
        logger.error(f"Service error: {e}")
    finally:
        await service.stop()

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Application interrupted by user")
    except Exception as e:
        logger.error(f"Application error: {e}")
    finally:
        logger.info("Application shutdown complete")
