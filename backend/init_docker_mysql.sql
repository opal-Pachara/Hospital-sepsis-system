-- =============================================================================
-- RTSAS Docker MySQL Initialization Script
-- รันอัตโนมัติภายใน Container `rtsas_auth_db` (ไม่แตะต้องฐานข้อมูล HOSxP ภายนอก)
-- สร้างทั้งฐานข้อมูลบัญชีผู้ใช้ (rtsas_auth) และฐานข้อมูลสถานะการรักษา (rtsas_dashboard)
-- =============================================================================

CREATE DATABASE IF NOT EXISTS `rtsas_auth`
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

CREATE DATABASE IF NOT EXISTS `rtsas_dashboard`
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

ALTER USER 'rtsas'@'%' IDENTIFIED WITH mysql_native_password BY 'rtsas';
GRANT ALL PRIVILEGES ON `rtsas_auth`.* TO 'rtsas'@'%';
GRANT ALL PRIVILEGES ON `rtsas_dashboard`.* TO 'rtsas'@'%';
FLUSH PRIVILEGES;
