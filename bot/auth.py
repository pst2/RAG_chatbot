import config

def is_admin(user_id: int) -> bool:
    return user_id in config.ADMIN_IDS
ADMIN_ONLY_MESSAGE = 'Tính năng này chỉ dành cho Quản trị viên (Admin) của hệ thống.'
