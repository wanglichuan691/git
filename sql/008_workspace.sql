-- 目录、回收站、目标上传与可配置分享

CREATE TABLE IF NOT EXISTS folders (
    id           BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    owner_id     BIGINT UNSIGNED NOT NULL,
    parent_id    BIGINT UNSIGNED NULL DEFAULT NULL,
    name         VARCHAR(128) NOT NULL,
    created_at   TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at   TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    deleted_at   DATETIME NULL DEFAULT NULL,
    delete_batch CHAR(64) NULL DEFAULT NULL,
    INDEX idx_folder_owner_parent (owner_id, parent_id),
    INDEX idx_folder_deleted (owner_id, deleted_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS delete_roots (
    batch_id      CHAR(64) PRIMARY KEY,
    owner_id      BIGINT UNSIGNED NOT NULL,
    item_id       BIGINT UNSIGNED NOT NULL,
    item_type     VARCHAR(8) NOT NULL,
    original_parent BIGINT UNSIGNED NULL DEFAULT NULL,
    created_at    TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_delete_root_owner (owner_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS upload_targets (
    upload_id    BIGINT UNSIGNED PRIMARY KEY,
    parent_id    BIGINT UNSIGNED NULL DEFAULT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

ALTER TABLE files
    ADD COLUMN parent_id BIGINT UNSIGNED NULL DEFAULT NULL,
    ADD COLUMN updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    ADD COLUMN deleted_at DATETIME NULL DEFAULT NULL,
    ADD COLUMN delete_batch CHAR(64) NULL DEFAULT NULL,
    ADD INDEX idx_file_owner_parent (owner_id, parent_id),
    ADD INDEX idx_file_deleted (owner_id, deleted_at);

ALTER TABLE shares
    MODIFY expire_at DATETIME NULL DEFAULT NULL,
    ADD COLUMN code_hash VARCHAR(160) NULL DEFAULT NULL,
    ADD COLUMN perm VARCHAR(8) NOT NULL DEFAULT 'read',
    ADD COLUMN visit_count INT UNSIGNED NOT NULL DEFAULT 0,
    ADD COLUMN canceled_at DATETIME NULL DEFAULT NULL,
    ADD INDEX idx_share_owner (owner_id);
