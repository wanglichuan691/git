-- 文件夹分享：文件与文件夹二选一，文件分享保持 file_id 不变

ALTER TABLE shares
    MODIFY file_id BIGINT UNSIGNED NULL DEFAULT NULL,
    ADD COLUMN folder_id BIGINT UNSIGNED NULL DEFAULT NULL;
