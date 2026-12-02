-- TinyDrive 文件表（阶段 2.3）

CREATE TABLE IF NOT EXISTS files (
    id           BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    owner_id     BIGINT UNSIGNED NOT NULL,
    filename     VARCHAR(255) NOT NULL,
    size_bytes   BIGINT UNSIGNED NOT NULL,
    storage_path VARCHAR(512) NOT NULL COMMENT '磁盘存储路径（按文件ID命名）',
    created_at   TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_owner (owner_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
