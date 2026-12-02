-- TinyDrive AI 分析（混合架构：C++ 负责文件与权限，Python 负责理解内容）
-- ai_tasks：异步分析任务；file_ai_results：按内容哈希缓存的分析结果；
-- file_tags：AI 建议经用户确认后才真正写入的标签。

CREATE TABLE IF NOT EXISTS ai_tasks (
    id           BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    owner_id     BIGINT UNSIGNED NOT NULL,
    task_type    VARCHAR(16) NOT NULL COMMENT 'summarize / classify',
    status       VARCHAR(16) NOT NULL DEFAULT 'queued'
                 COMMENT 'queued/running/succeeded/failed',
    file_ids     JSON NOT NULL COMMENT '用户选择的文件 ID 列表',
    result_json  JSON NULL COMMENT 'AI 结构化结果',
    error_message VARCHAR(512) NOT NULL DEFAULT '',
    created_at   TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at   TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
                 ON UPDATE CURRENT_TIMESTAMP,
    INDEX idx_owner (owner_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 按 (sha256, task_type, model) 缓存：内容没变就复用，不重复烧模型费用
CREATE TABLE IF NOT EXISTS file_ai_results (
    id           BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    file_id      BIGINT UNSIGNED NOT NULL,
    sha256       CHAR(64) NOT NULL,
    task_type    VARCHAR(16) NOT NULL,
    model_name   VARCHAR(64) NOT NULL,
    summary      TEXT NULL,
    keywords     JSON NULL,
    category     VARCHAR(64) NULL,
    confidence   DOUBLE NULL,
    created_at   TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uq_cache (sha256, task_type, model_name),
    INDEX idx_file (file_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- source 区分 AI 建议与用户确认；只有 confirmed=1 才真正生效
CREATE TABLE IF NOT EXISTS file_tags (
    id          BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    file_id     BIGINT UNSIGNED NOT NULL,
    tag         VARCHAR(64) NOT NULL,
    source      VARCHAR(8) NOT NULL DEFAULT 'ai' COMMENT 'ai / user',
    confidence  DOUBLE NOT NULL DEFAULT 1.0,
    confirmed   TINYINT NOT NULL DEFAULT 0 COMMENT '0=AI建议待确认 1=已生效',
    created_at  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uq_file_tag (file_id, tag),
    INDEX idx_file (file_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
