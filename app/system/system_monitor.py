"""JARVIS System Monitoring Module.

Monitors CPU, RAM, disk, battery, and network usage on Ubuntu Linux.
Optimized for low-RAM systems (7GB).
"""

import os
import logging
import subprocess
from typing import Dict, Any, Optional
import psutil

logger = logging.getLogger(__name__)


class SystemMonitor:
    """System monitoring for Ubuntu Linux desktop."""
    
    def get_cpu_info(self) -> Dict[str, Any]:
        """Get CPU usage and information."""
        try:
            cpu_percent = psutil.cpu_percent(interval=0.5)
            cpu_count = psutil.cpu_count(logical=False) or psutil.cpu_count(logical=True)
            freq = psutil.cpu_freq()
            
            info = {
                "cpu_percent": cpu_percent,
                "cpu_count": cpu_count,
            }
            
            if freq:
                info["cpu_freq_mhz"] = round(freq.current / 1000, 2) if freq.current else None
            
            return info
        except Exception as e:
            logger.error(f"CPU info error: {e}")
            return {"cpu_percent": 0, "cpu_count": 0}
    
    def get_ram_info(self) -> Dict[str, Any]:
        """Get RAM usage information."""
        try:
            mem = psutil.virtual_memory()
            
            # Calculate GB from bytes
            total_gb = round(mem.total / (1024 ** 3), 2)
            available_gb = round(mem.available / (1024 ** 3), 2)
            used_gb = round((mem.total - mem.available) / (1024 ** 3), 2)
            percent_used = mem.percent
            
            return {
                "total_gb": total_gb,
                "available_gb": available_gb,
                "used_gb": used_gb,
                "percent_used": percent_used,
                "is_low_memory": percent_used > 80,  # Warn when RAM > 80%
            }
        except Exception as e:
            logger.error(f"RAM info error: {e}")
            return {"total_gb": 0, "available_gb": 0, "used_gb": 0, "percent_used": 0, "is_low_memory": False}
    
    def get_disk_info(self) -> Dict[str, Any]:
        """Get disk usage information."""
        try:
            # Check home directory and root
            disk = psutil.disk_usage(os.path.expanduser("~"))
            
            total_gb = round(disk.total / (1024 ** 3), 2)
            used_gb = round(disk.used / (1024 ** 3), 2)
            free_gb = round(disk.free / (1024 ** 3), 2)
            percent_used = disk.percent
            
            return {
                "total_gb": total_gb,
                "used_gb": used_gb,
                "free_gb": free_gb,
                "percent_used": percent_used,
            }
        except Exception as e:
            logger.error(f"Disk info error: {e}")
            return {"total_gb": 0, "used_gb": 0, "free_gb": 0, "percent_used": 0}
    
    def get_battery_info(self) -> Optional[Dict[str, Any]]:
        """Get battery status if available."""
        try:
            if not psutil.sensors_battery():
                return None
            
            battery = psutil.sensors_battery()
            
            return {
                "percent": battery.percent,
                "power_plugged": battery.power_plugged,
                "secs_left": battery.secsleft if battery.secsleft != -1 else None,
            }
        except Exception as e:
            logger.error(f"Battery info error: {e}")
            return None
    
    def get_network_info(self) -> Dict[str, Any]:
        """Get network connection status."""
        try:
            # Get network interfaces
            net_io = psutil.net_io_counters()
            
            return {
                "bytes_sent": net_io.bytes_sent,
                "bytes_recv": net_io.bytes_recv,
                "packets_sent": net_io.packets_sent,
                "packets_recv": net_io.packets_recv,
                "is_connected": net_io.bytes_sent > 0 and net_io.bytes_recv > 0,
            }
        except Exception as e:
            logger.error(f"Network info error: {e}")
            return {"bytes_sent": 0, "bytes_recv": 0, "is_connected": False}
    
    def get_uptime(self) -> str:
        """Get system uptime."""
        try:
            with open("/proc/uptime", "r") as f:
                uptime_seconds = float(f.readline().split()[0])
                
                # Format
                days = int(uptime_seconds // 86400)
                hours = int((uptime_seconds % 86400) // 3600)
                minutes = int((uptime_seconds % 3600) // 60)
                
                parts = []
                if days > 0:
                    parts.append(f"{days}d")
                if hours > 0:
                    parts.append(f"{hours}h")
                if minutes > 0 or not parts:
                    parts.append(f"{minutes}m")
                
                return " ".join(parts) if parts else "0m"
        except Exception as e:
            logger.error(f"Uptime error: {e}")
            return "unknown"
    
    def get_system_stats(self) -> Dict[str, Any]:
        """Get comprehensive system statistics."""
        return {
            "cpu": self.get_cpu_info(),
            "ram": self.get_ram_info(),
            "disk": self.get_disk_info(),
            "battery": self.get_battery_info(),
            "network": self.get_network_info(),
            "uptime": self.get_uptime(),
        }