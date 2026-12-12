const fs = require('fs').promises;
const { resolveImportMaxFileSize } = require('@librechat/api');
const { logger } = require('@librechat/data-schemas');
const { getImporter } = require('./importers');
const { createImportBatchBuilder } = require('./importBatchBuilder');

const maxFileSize = resolveImportMaxFileSize();

/**
 * Job definition for importing a conversation.
 * @param {{ filepath: string, requestUserId: string, userRole?: string, interfaceConfig?: object, filters?: object, legacyPii?: object }} job
 */
const importConversations = async (job) => {
  const { filepath, requestUserId, userRole, interfaceConfig, filters, legacyPii } = job;
  try {
    logger.debug(`user: ${requestUserId} | Importing conversation(s) from file...`);

    const fileInfo = await fs.stat(filepath);
    if (fileInfo.size > maxFileSize) {
      throw new Error(
        `File size is ${fileInfo.size} bytes. It exceeds the maximum limit of ${maxFileSize} bytes.`,
      );
    }

    const fileData = await fs.readFile(filepath, 'utf8');
    let jsonData;
    try {
      jsonData = JSON.parse(fileData);
    } catch {
      const parseErr = new Error('Invalid JSON format');
      parseErr.statusCode = 400;
      parseErr.body = { error: 'invalid_json', message: '导入文件不是有效的 JSON 格式' };
      throw parseErr;
    }

    if (Array.isArray(jsonData) && jsonData.length === 0) {
      const emptyErr = new Error('No conversations found in import file');
      emptyErr.statusCode = 400;
      emptyErr.body = { error: 'empty_import', message: '导入文件不包含任何会话记录' };
      throw emptyErr;
    }

    let importer;
    try {
      importer = getImporter(jsonData);
    } catch (importerErr) {
      const unsupportedErr = new Error(importerErr?.message || 'Unsupported import format');
      unsupportedErr.statusCode = 400;
      unsupportedErr.body = {
        error: 'unsupported_format',
        message: unsupportedErr.message || '不支持的导入格式或缺少必填字段',
      };
      throw unsupportedErr;
    }

    if (typeof importer !== 'function') {
      const unsupportedErr = new Error('Unsupported import format');
      unsupportedErr.statusCode = 400;
      unsupportedErr.body = {
        error: 'unsupported_format',
        message: '不支持的导入格式或缺少必填字段',
      };
      throw unsupportedErr;
    }

    try {
      await importer(
        jsonData,
        requestUserId,
        (userId) =>
          legacyPii == null
            ? createImportBatchBuilder(userId, interfaceConfig, filters)
            : createImportBatchBuilder(userId, interfaceConfig, filters, legacyPii),
        userRole,
      );
    } catch (runErr) {
      if (runErr?.statusCode) {
        throw runErr;
      }
      const validationErr = new Error(runErr?.message || 'Invalid conversation record in import file');
      validationErr.statusCode = 400;
      validationErr.body = {
        error: 'invalid_import_record',
        message: validationErr.message || '导入文件中存在字段缺失或格式错误的记录',
      };
      throw validationErr;
    }
    logger.debug(`user: ${requestUserId} | Finished importing conversations`);
  } catch (error) {
    logger.error(`user: ${requestUserId} | Failed to import conversation: `, error);
    throw error; // throw error all the way up so request does not return success
  } finally {
    try {
      await fs.unlink(filepath);
    } catch (error) {
      logger.error(`user: ${requestUserId} | Failed to delete file: ${filepath}`, error);
    }
  }
};

module.exports = importConversations;
