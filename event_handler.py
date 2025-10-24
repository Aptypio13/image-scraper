"""
Event handler for managing inter-module communication
"""
import asyncio
import logging
from typing import Dict, List, Callable, Any
from collections import defaultdict
from events import Event, EventType
from config import config

logger = logging.getLogger(__name__)

class EventHandler:
    """Central event handler for the system"""
    
    def __init__(self):
        self.event_queue = asyncio.Queue(maxsize=config.queue.max_size)
        self.subscribers: Dict[EventType, List[Callable]] = defaultdict(list)
        self.running = False
        self.tasks: List[asyncio.Task] = []
        
    async def start(self):
        """Start the event handler"""
        self.running = True
        # Start event processing task
        self.tasks.append(asyncio.create_task(self._process_events()))
        logger.info("Event handler started")
        
    async def stop(self):
        """Stop the event handler"""
        self.running = False
        # Cancel all tasks
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        logger.info("Event handler stopped")
        
    def subscribe(self, event_type: EventType, handler: Callable[[Event], None]):
        """Subscribe to an event type"""
        self.subscribers[event_type].append(handler)
        logger.debug(f"Subscribed to {event_type} events")
        
    def unsubscribe(self, event_type: EventType, handler: Callable[[Event], None]):
        """Unsubscribe from an event type"""
        if handler in self.subscribers[event_type]:
            self.subscribers[event_type].remove(handler)
            logger.debug(f"Unsubscribed from {event_type} events")
            
    async def publish(self, event: Event):
        """Publish an event"""
        try:
            await self.event_queue.put(event)
            logger.debug(f"Published event: {event.type} from {event.source_module}")
        except asyncio.QueueFull:
            logger.error(f"Event queue is full, dropping event: {event.type}")
            
    async def _process_events(self):
        """Process events from the queue"""
        while self.running:
            try:
                # Wait for event with timeout
                event = await asyncio.wait_for(
                    self.event_queue.get(), 
                    timeout=1.0
                )
                
                # Notify subscribers
                await self._notify_subscribers(event)
                
                # Mark task as done
                self.event_queue.task_done()
                
            except asyncio.TimeoutError:
                # Timeout is normal, continue processing
                continue
            except Exception as e:
                logger.error(f"Error processing event: {e}")
                
    async def _notify_subscribers(self, event: Event):
        """Notify all subscribers of an event"""
        handlers = self.subscribers.get(event.type, [])
        
        if not handlers:
            logger.debug(f"No subscribers for event type: {event.type}")
            return
            
        # Create tasks for all handlers
        tasks = []
        for handler in handlers:
            task = asyncio.create_task(self._call_handler(handler, event))
            tasks.append(task)
            
        # Wait for all handlers to complete
        await asyncio.gather(*tasks, return_exceptions=True)
        
    async def _call_handler(self, handler: Callable, event: Event):
        """Call a single event handler"""
        try:
            if asyncio.iscoroutinefunction(handler):
                await handler(event)
            else:
                handler(event)
        except Exception as e:
            logger.error(f"Error in event handler {handler.__name__}: {e}")
            
    def get_stats(self) -> Dict[str, Any]:
        """Get event handler statistics"""
        return {
            "queue_size": self.event_queue.qsize(),
            "subscribers": {event_type.value: len(handlers) 
                          for event_type, handlers in self.subscribers.items()},
            "running": self.running
        }

# Global event handler instance
event_handler = EventHandler()
