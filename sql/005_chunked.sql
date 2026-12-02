-- TinyDrive 分片上传 / 断点续传（阶段 3.3b）
-- uploads：一次上传任务；upload_chunks：已收到的分片，主键天然去重（重传幂等）。

CREATE TABLE IF NOT EXISTS uploads (
    id           BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    owner_id     BIGINT UNSIGNED NOT NULL,
    filename     VARCHAR(255) NOT NULL,
    total_size   BIGINT UNSIGNED NOT NULL,
    total_chunks INT UNSIGNED NOT NULL,
    status       VARCHAR(16) NOT NULL DEFAULT 'uploading',
    created_at   TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_owner (owner_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS upload_chunks (
    upload_id   BIGINT UNSIGNED NOT NULL,
    chunk_index INT UNSIGNED NOT NULL,
    size_bytes  BIGINT UNSIGNED NOT NULL,
    PRIMARY KEY (upload_id, chunk_index)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
