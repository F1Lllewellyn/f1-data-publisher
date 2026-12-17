/**
 * F1 capture Drive relay (Apps Script web app, runs as the Drive owner).
 *
 * GitHub Actions POSTs each capture part here as JSON. The relay checks the
 * shared secret, checks the received bytes against the sender's SHA-256,
 * saves them as a NEW file in one folder you own (never overwrites, never
 * deletes), reads the saved file back and returns its SHA-256 so the sender
 * can verify the Drive copy byte for byte.
 *
 * Script Properties, both written by setup() below:
 *   RELAY_SECRET  random string, same value as GitHub secret GDRIVE_RELAY_SECRET
 *   FOLDER_ID     id of the Drive folder that receives the copies
 */
var MAX_PART_BYTES = 10 * 1024 * 1024;
var NAME_RE = /^[A-Za-z0-9_.-]{1,200}$/;
var SHA_RE = /^[0-9a-f]{64}$/;

function doPost(e) {
  try {
    var props = PropertiesService.getScriptProperties();
    var secret = props.getProperty('RELAY_SECRET');
    var folderId = props.getProperty('FOLDER_ID');
    if (!secret || secret.length < 32 || !folderId) return reply_({ok: false, error: 'RELAY_NOT_CONFIGURED'});
    var req = JSON.parse(e.postData.contents);
    if (!sameText_(String(req.secret || ''), secret)) return reply_({ok: false, error: 'UNAUTHORIZED'});
    if (req.action === 'ping') {
      DriveApp.getFolderById(folderId);  // proves the folder is reachable
      return reply_({ok: true, action: 'ping'});
    }
    if (req.action !== 'put') return reply_({ok: false, error: 'BAD_ACTION'});
    var sub = String(req.folder || ''), name = String(req.name || ''), want = String(req.sha256 || '');
    if (!NAME_RE.test(sub) || !NAME_RE.test(name) || !SHA_RE.test(want)) return reply_({ok: false, error: 'BAD_REQUEST'});
    var bytes = Utilities.base64Decode(String(req.data_b64 || ''));
    if (bytes.length > MAX_PART_BYTES || bytes.length !== req.bytes) return reply_({ok: false, error: 'SIZE_MISMATCH'});
    if (sha256_(bytes) !== want) return reply_({ok: false, error: 'RECEIVED_SHA_MISMATCH'});

    var lock = LockService.getScriptLock();
    lock.waitLock(60000);
    var file, reused = false;
    try {
      var folder = subfolder_(DriveApp.getFolderById(folderId), sub);
      var same = folder.getFilesByName(name);
      while (same.hasNext()) {
        var old = same.next();
        if (sha256_(old.getBlob().getBytes()) === want) { file = old; reused = true; break; }
        return reply_({ok: false, error: 'NAME_EXISTS_WITH_OTHER_BYTES'});  // never overwrite
      }
      if (!file) file = folder.createFile(Utilities.newBlob(bytes, 'application/octet-stream', name));
    } finally {
      lock.releaseLock();
    }
    var back = DriveApp.getFileById(file.getId()).getBlob().getBytes();  // read-back
    return reply_({ok: true, file_id: file.getId(), folder_id: file.getParents().next().getId(),
                   name: name, folder: sub, bytes: back.length, sha256: sha256_(back), reused: reused});
  } catch (err) {
    return reply_({ok: false, error: 'RELAY_ERROR'});  // no error text: it could echo inputs
  }
}

function subfolder_(root, name) {
  var it = root.getFoldersByName(name);
  return it.hasNext() ? it.next() : root.createFolder(name);
}

function sha256_(bytes) {
  return Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256, bytes)
      .map(function (b) { return ('0' + ((b + 256) % 256).toString(16)).slice(-2); }).join('');
}

function sameText_(a, b) {
  if (a.length !== b.length) return false;
  var diff = 0;
  for (var i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}

function reply_(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj)).setMimeType(ContentService.MimeType.JSON);
}

/**
 * Run ONCE from the editor (Run > setup). Creates the Drive folder
 * "F1 Capture Originals" (or keeps the one already set) and a random secret.
 * Nothing secret is logged: read RELAY_SECRET under Project Settings >
 * Script Properties, paste it into GitHub, and do not copy it anywhere else.
 */
function setup() {
  var props = PropertiesService.getScriptProperties();
  if (!props.getProperty('FOLDER_ID')) {
    props.setProperty('FOLDER_ID', DriveApp.createFolder('F1 Capture Originals').getId());
  }
  if (!props.getProperty('RELAY_SECRET')) {
    props.setProperty('RELAY_SECRET', Utilities.getUuid().replace(/-/g, '') + Utilities.getUuid().replace(/-/g, ''));
  }
  Logger.log('Folder: https://drive.google.com/drive/folders/' + props.getProperty('FOLDER_ID'));
  Logger.log('Secret is set. Read it under Project Settings > Script Properties (RELAY_SECRET).');
}
