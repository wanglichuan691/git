-- TinyDrive 初始化脚本（阶段 2.1）
-- 用法: mysql -u<user> -p <database> < sql/001_init.sql

CREATE TABLE IF NOT EXISTS users (
    id            BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    username      VARCHAR(64)  NOT NULL UNIQUE,
    password_hash VARCHAR(160) NOT NULL COMMENT '盐$SHA256(盐:密码)',
    quota_bytes   BIGINT UNSIGNED NOT NULL DEFAULT 1073741824 COMMENT '存储配额，默认 1GB',
    created_at    TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
