"""兼容转发层：真实实现已下沉至 ``services.process_supervisor``。

保留本模块导出同一类对象（``is`` 同一引用），使 ``runtime`` 各模块与回归套件对
``ProcessSupervisor`` 类方法的打桩继续原样生效，同时解除 ``settings.discovery``
与 ``services.script_tool_installer`` 对 ``runtime`` 层的反向依赖。
"""

from ..services.process_supervisor import ProcessSnapshot, ProcessSupervisor

__all__ = ["ProcessSnapshot", "ProcessSupervisor"]
