import { issueSignedToken, presignUrl } from '@vercel/blob';

const MAX_UPLOAD_BYTES = 256 * 1024 * 1024;
const FILE_TYPES = {
  csv: 'text/csv',
  xls: 'application/vnd.ms-excel',
  xlsx: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  zip: 'application/zip',
};
const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function jsonResponse(body, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

export default async function handler(request) {
  if (request.method !== 'POST') {
    return jsonResponse({ detail: 'Method not allowed.' }, 405);
  }

  let pathname;
  try {
    ({ pathname } = await request.json());
  } catch {
    return jsonResponse({ detail: 'Request must contain a valid JSON body.' }, 400);
  }

  if (typeof pathname !== 'string') {
    return jsonResponse({ detail: 'A temporary upload pathname is required.' }, 400);
  }

  const [prefix, uploadId, filename, ...extraParts] = pathname.split('/');
  const extension = filename?.split('.').pop()?.toLowerCase();
  const contentType = FILE_TYPES[extension];
  if (
    prefix !== 'uploads'
    || !UUID_PATTERN.test(uploadId || '')
    || !filename
    || filename === '.'
    || filename === '..'
    || filename.length > 200
    || /[\\\u0000-\u001f]/.test(filename)
    || extraParts.length
    || !contentType
  ) {
    return jsonResponse({ detail: 'Only CSV, Excel, or ZIP uploads are accepted.' }, 400);
  }

  try {
    const validUntil = Date.now() + 60 * 60 * 1000;
    const token = await issueSignedToken({
      pathname,
      operations: ['put'],
      allowedContentTypes: [contentType],
      maximumSizeInBytes: MAX_UPLOAD_BYTES,
      validUntil,
    });
    const { presignedUrl } = await presignUrl(token, {
      operation: 'put',
      pathname,
      access: 'private',
      allowedContentTypes: [contentType],
      maximumSizeInBytes: MAX_UPLOAD_BYTES,
      addRandomSuffix: false,
      allowOverwrite: false,
      ttlDays: 1,
      validUntil,
    });
    return jsonResponse({ url: presignedUrl, contentType });
  } catch {
    return jsonResponse(
      { detail: 'Could not prepare a private Blob upload. Check the Vercel Blob store connection.' },
      503,
    );
  }
}
