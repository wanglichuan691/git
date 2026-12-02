-- TinyDrive 内容寻址去重（阶段 3.3）
-- blobs 存文件实体（按 SHA-256 寻址 + 引用计数），files 指向 blob。
-- 历史行 blob_id 为 NULL，继续使用 files.storage_path（向后兼容）。

CREATE TABLE IF NOT EXISTS blobs (
    id           BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    sha256       CHAR(64) NOT NULL UNIQUE,
    size_bytes   BIGINT UNSIGNED NOT NULL,
    ref_count    INT UNSIGNED NOT NULL DEFAULT 0 COMMENT '引用数，归零删除实体',
    storage_path VARCHAR(512) NOT NULL,
    created_at   TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- MySQL 8 不支持 ADD COLUMN IF NOT EXISTS，本脚本只执行一次
ALTER TABLE files ADD COLUMN blob_id BIGINT UNSIGNED NULL DEFAULT NULL;
