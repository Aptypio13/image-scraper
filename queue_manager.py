"""
Queue manager for handling async operations
"""
import asyncio
import logging
from typing import Any, Callable, Dict, List
from dataclasses import dataclass
from config import config

logger = logging.getLogger(__name__)

@dataclass
class QueueTask:
    """Represents a task in the queue"""
    id: str
    task_type: str
    data: Dict[str, Any]
    priority: int = 0
    retry_count: int = 0
    max_retries: int = 3

class QueueManager:
    """Manages async task queues"""
    
    def __init__(self):
        self.queues: Dict[str, asyncio.Queue] = {}
        self.workers: Dict[str, List[asyncio.Task]] = {}
        self.running = False
        self.task_handlers: Dict[str, Callable] = {}
        
    async def start(self):
        """Start the queue manager"""
        self.running = True
        
        # Create queues for different task types
        self.queues = {
            'website_parsing': asyncio.Queue(maxsize=config.queue.max_size),
            'image_scraping': asyncio.Queue(maxsize=config.queue.max_size),
            'high_priority': asyncio.Queue(maxsize=config.queue.max_size)
        }
        
        # Start workers for each queue
        for queue_name in self.queues.keys():
            self.workers[queue_name] = []
            for i in range(config.queue.worker_count):
                worker = asyncio.create_task(
                    self._worker(queue_name, f"worker-{i}")
                )
                self.workers[queue_name].append(worker)
                
        logger.info(f"Queue manager started with {config.queue.worker_count} workers per queue")
        
    async def stop(self):
        """Stop the queue manager"""
        self.running = False
        
        # Cancel all workers
        for worker_list in self.workers.values():
            for worker in worker_list:
                worker.cancel()
                
        # Wait for workers to finish
        for worker_list in self.workers.values():
            await asyncio.gather(*worker_list, return_exceptions=True)
            
        logger.info("Queue manager stopped")
        
    def register_handler(self, task_type: str, handler: Callable):
        """Register a handler for a specific task type"""
        self.task_handlers[task_type] = handler
        logger.debug(f"Registered handler for task type: {task_type}")
        
    async def enqueue_task(self, task_type: str, data: Dict[str, Any], 
                          priority: int = 0, queue_name: str = None) -> str:
        """Enqueue a task"""
        import uuid
        task_id = str(uuid.uuid4())
        
        # Determine queue based on priority and task type
        if priority > 5:
            queue_name = 'high_priority'
        elif queue_name is None:
            queue_name = task_type
            
        if queue_name not in self.queues:
            raise ValueError(f"Unknown queue: {queue_name}")
            
        task = QueueTask(
            id=task_id,
            task_type=task_type,
            data=data,
            priority=priority
        )
        
        try:
            await self.queues[queue_name].put(task)
            logger.debug(f"Enqueued task {task_id} of type {task_type}")
            return task_id
        except asyncio.QueueFull:
            logger.error(f"Queue {queue_name} is full, dropping task {task_id}")
            raise
            
    async def _worker(self, queue_name: str, worker_name: str):
        """Worker coroutine that processes tasks"""
        logger.debug(f"Worker {worker_name} started for queue {queue_name}")
        
        while self.running:
            try:
                # Get task from queue with timeout
                task = await asyncio.wait_for(
                    self.queues[queue_name].get(),
                    timeout=1.0
                )
                
                # Process task
                await self._process_task(task)
                
                # Mark task as done
                self.queues[queue_name].task_done()
                
            except asyncio.TimeoutError:
                # Timeout is normal, continue
                continue
            except Exception as e:
                logger.error(f"Error in worker {worker_name}: {e}")
                
        logger.debug(f"Worker {worker_name} stopped")
        
    async def _process_task(self, task: QueueTask):
        """Process a single task"""
        try:
            handler = self.task_handlers.get(task.task_type)
            if not handler:
                logger.error(f"No handler for task type: {task.task_type}")
                return
                
            # Call handler
            if asyncio.iscoroutinefunction(handler):
                await handler(task.data)
            else:
                handler(task.data)
                
            logger.debug(f"Processed task {task.id} of type {task.task_type}")
            
        except Exception as e:
            logger.error(f"Error processing task {task.id}: {e}")
            
            # Retry logic
            if task.retry_count < task.max_retries:
                task.retry_count += 1
                logger.info(f"Retrying task {task.id} (attempt {task.retry_count})")
                
                # Re-enqueue with delay
                await asyncio.sleep(2 ** task.retry_count)  # Exponential backoff
                await self.queues[task.task_type].put(task)
            else:
                logger.error(f"Task {task.id} failed after {task.max_retries} retries")
                
    def get_queue_stats(self) -> Dict[str, Any]:
        """Get queue statistics"""
        stats = {}
        for queue_name, queue in self.queues.items():
            stats[queue_name] = {
                'size': queue.qsize(),
                'max_size': queue.maxsize,
                'workers': len(self.workers.get(queue_name, []))
            }
        return stats

# Global queue manager instance
queue_manager = QueueManager()
