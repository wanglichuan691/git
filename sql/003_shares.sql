-- TinyDrive 分享链接表（阶段 2.4）

CREATE TABLE IF NOT EXISTS shares (
    id         BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    token      CHAR(64) NOT NULL UNIQUE COMMENT '分享令牌（随机 hex）',
    file_id    BIGINT UNSIGNED NOT NULL,
    owner_id   BIGINT UNSIGNED NOT NULL COMMENT '创建者，撤销时校验归属',
    expire_at  TIMESTAMP NOT NULL COMMENT '过期时间，过期返回 410',
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_file (file_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
