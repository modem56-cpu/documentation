const DOMAIN                = "yokly.gives";
const SHEET_LOGS            = "AuditLogs";
const SHEET_STATUS          = "AuditStatus";
const MAX_THREADS_PER_USER  = 50;

// Property keys
const PROP                 = PropertiesService.getScriptProperties();
const LAST_SCAN_DATE_PROP  = "LAST_SCAN_DATE";
const LAST_SCAN_ID_PROP    = "LAST_SCAN_ID";
const LAST_SCAN_EMAIL_PROP = "LAST_SCAN_EMAIL";
const RESUME_PROP          = "RESUME";
const OFFSET_PROP          = "OFFSET";

const LAST_ID_PROP = 'LAST_PROCESSED_ID';

const MAX_EXECUTION_MS      = 5.5 * 60 * 1000;   // 5.5 minutes
const FATHOM_LINK_PATTERN = /(?:https:\/\/fathom\.video\/calls\/|https%3A%2F%2Ffathom\.video%2Fcalls%2F)([0-9A-Za-z_-]+)/g;

const ORIGINAL_SINCE_PROP = 'ORIGINAL_SINCE';

function twoYearsAgo() {
  const d = new Date();
  d.setFullYear(d.getFullYear() - 2);
  return d;
}

// ─────────────────────────────────────────────────────────────────────────────
// Persist / retrieve last scan date
function setLastScanDate(d) {
  Logger.log(`Debug: setLastScanDate → ${d.toISOString()}`);
  PROP.setProperty(LAST_SCAN_DATE_PROP, d.toISOString());
}

function getLastScanDate() {
  const iso = PROP.getProperty(LAST_SCAN_DATE_PROP);
  return iso ? new Date(iso)
             : ( () => { let d = new Date(); d.setFullYear(d.getFullYear()-2); return d; } )();
}

function getLastScanId() {
  return PROP.getProperty(LAST_SCAN_ID_PROP) || "";
}

function getLastScanEmail() {
  return PROP.getProperty(LAST_SCAN_EMAIL_PROP) || "";
}

// Persist / log the very last link ID we saw
function setLastScanId(idTag, email) {
  Logger.log(`Debug: setLastScanId → ${idTag} @ ${email}`);
  PROP.setProperty(LAST_SCAN_ID_PROP,    idTag);
  PROP.setProperty(LAST_SCAN_EMAIL_PROP, email);
  
  // Also update the status sheet
  const st = SpreadsheetApp.getActiveSpreadsheet().getSheetByName(SHEET_STATUS);
  st.getRange(4,2).setValue(idTag);
  st.getRange(5,2).setValue(email);
}

// ─────────────────────────────────────────────────────────────────────────────
// MAIN ENTRYPOINT
// Entry point for a fresh or resumed full audit
function runFullAudit() {
  const startTime = new Date();
  const isResume  = PROP.getProperty(RESUME_PROP) === 'true';

  // Decide the window start—keep ORIGINAL_SINCE for all resumes
  let sinceDate;
  if (isResume) {
    const iso = PROP.getProperty(ORIGINAL_SINCE_PROP);
    sinceDate = iso ? new Date(iso) : twoYearsAgo();
  } else {
    sinceDate = twoYearsAgo();
    PROP.setProperty(ORIGINAL_SINCE_PROP, sinceDate.toISOString());
    initializeAuditSheets();
  }

  // Determine where to start in the user list
  const users = getAllDomainUsers(DOMAIN);
  let idx = 0;
  const lastEmail = isResume ? getLastScanEmail() : '';
  if (isResume && lastEmail) {
    const i = users.findIndex(u => u.primaryEmail === lastEmail);
    idx = i >= 0 ? i : 0;
  }

  // 1) Finish the resume user (if resuming)
  if (isResume) {
    const lastId = getLastScanId();
    // scanUserMailbox returns false if it hit timeout (and scheduled a trigger)
    if (!scanUserMailbox(users[idx], sinceDate, lastId, startTime)) {
      Logger.log('⏸ Paused mid-user, will auto-resume...');
      return;
    }
    idx++;
  }

  // 2) Then scan everyone else from idx→end
  for (; idx < users.length; idx++) {
    if (!scanUserMailbox(users[idx], sinceDate, null, startTime)) {
      Logger.log(`⏸ Paused at user ${users[idx].primaryEmail}, will auto-resume...`);
      return;
    }
  }

  // ── All done ─────────────────────────────
  printRecommendations();
  writeStatusSummary(startTime, '', []);
  setLastScanDate(startTime);
  PROP.deleteProperty(RESUME_PROP);
  MailApp.sendEmail(
    Session.getEffectiveUser().getEmail(),
    'Fathom Audit Complete',
    `Your audit finished at ${new Date().toLocaleString()}.`
  );
  Logger.log('✅ Full audit completed');
}

function resumeFullAudit() {
  runFullAudit();
}

// ─────────────────────────────────────────────────────────────────────────────
// Shared helper: do both scans, bail out early if a scan sets RESUME_PROP
function _runScans(startTime, sinceDate, offset, lastScanId) {
  const errors     = [];
  const emailLinks = scanAgapayEmailsForFathomLinks(errors, sinceDate, offset, startTime, lastScanId);
  if (PROP.getProperty(RESUME_PROP)) return { emailLinks, driveLinks:0, errors };

  const driveLinks = 0;

  // interim status so you see progress
  writeStatusSummary(startTime, emailLinks + driveLinks, errors, PROP.getProperty(LAST_SCAN_ID_PROP));
  return { emailLinks, driveLinks, errors };
}

// ─────────────────────────────────────────────────────────────────────────────
// Shared helper: when everything’s done, send summary, clear props, record date
function finalizeAudit(startTime, { emailLinks, driveLinks, errors }) {
  const total = emailLinks + (driveLinks || 0);
  printRecommendations();
  writeStatusSummary(startTime, total, errors, PROP.getProperty(LAST_SCAN_ID_PROP));
  setLastScanDate(startTime);
  PROP.deleteProperty(RESUME_PROP);
  PROP.deleteProperty(LAST_SCAN_ID_PROP);
  PROP.deleteProperty(LAST_SCAN_EMAIL_PROP);
  MailApp.sendEmail(
    Session.getEffectiveUser().getEmail(),
    `Fathom Audit Complete: ${total} link(s) found`,
    [
      `Started: ${startTime.toLocaleString()}`,
      `Links found: ${total}`,
      errors.length ? `Errors:\n${errors.join('\n')}` : `No errors.`
    ].join('\n\n')
  );
  Logger.log('✅ Full audit completed');
}

function scanUserMailbox(user, sinceDate, resumeFromMsgId, startTime) {
  Logger.log(`scanUserMailbox: ${user.primaryEmail}, resumeFromMsgId=${resumeFromMsgId}`);
  const token = getAccessTokenForUser(user.primaryEmail);
  const after = Utilities.formatDate(sinceDate, Session.getScriptTimeZone(), "yyyy/MM/dd");
  const query = resumeFromMsgId ? "fathom" : `fathom after:${after}`;
  const msgs  = searchUserMessagesAllPages(token, user.primaryEmail, query);
  let skipping = Boolean(resumeFromMsgId);
  const sheet = SpreadsheetApp.getActiveSpreadsheet().getSheetByName(SHEET_LOGS);
  
  for (const m of msgs) {
    // ⏱️ timeout?
    if (Date.now() - startTime > MAX_EXECUTION_MS) {
      setLastScanId(`msg ${m.id}`, user.primaryEmail);
      PROP.setProperty(RESUME_PROP,'true');
      ScriptApp.newTrigger('resumeFullAudit').timeBased().after(60*1000).create();
      Logger.log(`Timeout—will resume at msg ${m.id}`);
      return false;
    }
    const idTag = `msg ${m.id}`;
    if (skipping) {
      if (idTag === resumeFromMsgId) skipping = false;
      continue;
    }
    // process body
    const full = getMessageBody(token, user.primaryEmail, m.id);
    const hdrs = full.payload.headers || [];
    const date = full.internalDate ? new Date(Number(full.internalDate)) : new Date();
    const body = extractHtmlBodyFromPayload(full.payload) || "";
    for (const mm of body.matchAll(FATHOM_LINK_PATTERN)) {
      sheet.appendRow([
        user.primaryEmail,
        `https://fathom.video/calls/${mm[1]}`,
        'Email',
        date,
        new Date(),
        (hdrs.find(h=>h.name==='From')||{}).value||'',
        hdrs.filter(h=>['To','Cc','Bcc'].includes(h.name)).map(h=>h.value).join(', '),
        m.id
      ]);
      setLastScanId(idTag, user.primaryEmail);
    }
  }
  Logger.log(`Finished scanning ${user.primaryEmail}`);
  return true;
}

// ─────────────────────────────────────────────────────────────────────────────
// 2) scan Gmail for links
function scanAgapayEmailsForFathomLinks(
  errors,
  sinceDate,
  offset,
  startTime,
  lastScanId = '',
  lastScanEmail = '',
  isResume = false
) {
  const users     = getAllDomainUsers(DOMAIN);
  const afterDate = Utilities.formatDate(sinceDate, Session.getScriptTimeZone(), "yyyy/MM/dd");
  const logSheet  = SpreadsheetApp.getActiveSpreadsheet().getSheetByName(SHEET_LOGS);
  let totalLinks  = 0;

  for (let i = offset; i < users.length; i++) {
    if (Date.now() - startTime > MAX_EXECUTION_MS) {
      Logger.log("⚠️ Approaching time limit; scheduling continuation");
      PROP.setProperty('RESUME', 'true');
      PROP.setProperty('OFFSET', i.toString());
      ScriptApp.newTrigger('resumeFullAudit')
               .timeBased()
               .after(1 * 60 * 1000)
               .create();
      return totalLinks;
    }

    const email = users[i].primaryEmail;
    Logger.log(`Debug: email #${i} → ${email}`);
    let skipToLastId = isResume && (email === lastScanEmail);
    let foundLastId = false;

    try {
      const token    = getAccessTokenForUser(email);
      const messages = searchUserMessagesAllPages(token, email, `fathom after:${afterDate}`);
      Logger.log(`   found ${messages.length} messages`);
      for (const msg of messages) {
        const idTag = `msg ${msg.id}`;

        // If this is the resume user, skip until we hit lastScanId (inclusive)
        if (skipToLastId && !foundLastId) {
          if (idTag === lastScanId) {
            foundLastId = true; // process this one!
          } else {
            continue;
          }
        }
        // Now: process all messages for this user after the resume point

        const fullMsg = getMessageBody(token, email, msg.id);
        const hdrs    = fullMsg.payload.headers || [];
        const date    = fullMsg.internalDate
                          ? new Date(Number(fullMsg.internalDate))
                          : new Date();
        const body    = extractHtmlBodyFromPayload(fullMsg.payload) || "";
        const matches = [...body.matchAll(FATHOM_LINK_PATTERN)];
        for (const m of matches) {
          const link = `https://fathom.video/calls/${m[1]}`;
          Logger.log(`   logging ${idTag}@${email}`);
          logSheet.appendRow([
            email, link, 'Email', date, new Date(),
            (hdrs.find(h=>h.name==='From')||{}).value||'',
            hdrs.filter(h=>['To','Cc','Bcc'].includes(h.name)).map(h=>h.value).join(', '),
            msg.id
          ]);
          totalLinks++;
          setLastScanId(idTag, email);
        }
      }
    } catch (e) {
      const err = `Gmail:${email} - ${e.message}`;
      Logger.log(`Error: ${err}`);
      errors.push(err);
    }
    // after first user (resume), always process everything as usual
    skipToLastId = false;
  }
  Logger.log(`Debug: total email links = ${totalLinks}`);
  return totalLinks;
}

function scanAgapayEmailsForFathomLinksForResumeUser(errors, sinceDate, resumeEmail, lastScanId, startTime) {
  Logger.log(`Scanning resume user: ${resumeEmail} from lastScanId: ${lastScanId}`);
  let skipping = true;
  let totalLinks = 0;
  // Remove date filter for resume scan to guarantee lastScanId is found
  // (unless you have millions of emails per user)
  const query = `fathom`; // Remove "after" filter!
  const logSheet  = SpreadsheetApp.getActiveSpreadsheet().getSheetByName(SHEET_LOGS);

  try {
    const token    = getAccessTokenForUser(resumeEmail);
    const messages = searchUserMessagesAllPages(token, resumeEmail, query);
    Logger.log(`Found ${messages.length} messages for resume user`);

    for (const msg of messages) {
      // Time check for Apps Script limit
      if (Date.now() - startTime > MAX_EXECUTION_MS) {
        Logger.log('⚠️ Approaching time limit; scheduling continuation…');
        PROP.setProperty('RESUME', 'true');
        PROP.setProperty('LAST_SCAN_ID', `msg ${msg.id}`);
        PROP.setProperty('LAST_SCAN_EMAIL', resumeEmail);
        ScriptApp.newTrigger('resumeFullAudit')
                 .timeBased()
                 .after(1 * 60 * 1000)
                 .create();
        return totalLinks;
      }

      const idTag = `msg ${msg.id}`;
      if (skipping) {
        // skip until we hit the last scanned message, then resume AFTER it
        if (idTag === lastScanId) {
          skipping = false;
        }
        continue;
      }

      // After resume point, process all
      const fullMsg = getMessageBody(token, resumeEmail, msg.id);
      const hdrs    = fullMsg.payload.headers || [];
      const date    = fullMsg.internalDate
                        ? new Date(Number(fullMsg.internalDate))
                        : new Date();
      const body    = extractHtmlBodyFromPayload(fullMsg.payload) || "";
      const matches = [...body.matchAll(FATHOM_LINK_PATTERN)];
      for (const m of matches) {
        const link = `https://fathom.video/calls/${m[1]}`;
        Logger.log(`   logging ${idTag}@${resumeEmail}`);
        logSheet.appendRow([
          resumeEmail, link, 'Email', date, new Date(),
          (hdrs.find(h=>h.name==='From')||{}).value||'',
          hdrs.filter(h=>['To','Cc','Bcc'].includes(h.name)).map(h=>h.value).join(', '),
          msg.id
        ]);
        totalLinks++;
        setLastScanId(idTag, resumeEmail);
      }
    }
  } catch (e) {
    const err = `Gmail:${resumeEmail} - ${e.message}`;
    Logger.log(`Error: ${err}`);
    errors.push(err);
  }
  Logger.log(`Finished scanning resume user: ${resumeEmail}`);
  return totalLinks;
}

// ─────────────────────────────────────────────────────────────────────────────
// 4) initialize sheets
function initializeAuditSheets() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  // Logs
  const logH = ['Email','FathomLink','Event','Sent Date','Scan Timestamp','Sender','Recipients','Details'];
  const logS = ss.getSheetByName(SHEET_LOGS) || ss.insertSheet(SHEET_LOGS);
  logS.clear().getRange(1,1,1,logH.length).setValues([logH]);
  // Status
  const statS = ss.getSheetByName(SHEET_STATUS) || ss.insertSheet(SHEET_STATUS);
  statS.clear().getRange(1,1,1,2).setValues([['Field','Value']]);
}

// ─────────────────────────────────────────────────────────────────────────────
// 5) write summary (including Last Scan ID)
function writeStatusSummary(startTime, matches, errors) {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const st = ss.getSheetByName(SHEET_STATUS);
  const lastMonth = new Date(startTime.getFullYear(), startTime.getMonth(), 0).toISOString();
  const rows = [
    ['✅ Completed',''],
    ['Start Time',           startTime.toLocaleString()],
    ['Last Scan ID',         getLastScanId()],
    ['Last Scan Email',      getLastScanEmail()],
    ['Last Month Processed', lastMonth],
    ['Matches Found',        matches.toString()],
    ['Errors',               errors.join('\n')]
  ];
  st.clearContents().getRange(1,1,rows.length,2).setValues(rows);
}

// Print sheet contents to the execution log
function printSheetContents() {
  Logger.log('Printing sheet contents');
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const logData = ss.getSheetByName(SHEET_LOGS).getDataRange().getValues();
  const statusData = ss.getSheetByName(SHEET_STATUS).getDataRange().getValues();
  Logger.log('--- AuditLogs ---');
  logData.forEach(row => Logger.log(row.join(' | ')));
  Logger.log('--- AuditStatus ---');
  statusData.forEach(row => Logger.log(row.join(' | ')));
}

// Logs best-practice recommendations
function printRecommendations() {
  const rec = [
    '1. Ensure users share or transfer recording links before off-boarding.',
    '2. Use Fathom admin console to reassign or export recordings post-deletion.',
    '3. Maintain a registry of installed extensions and user plans for proactive audits.',
    '4. Consider paginating or batching for large domains to avoid quota issues.'
  ].join('\n');
  Logger.log(`Recommendations for future audits:\n${rec}`);
}

// Helper: Retrieves all users in the domain
function getAllDomainUsers(domain) {
  let users = [], pageToken;
  do {
    const resp = AdminDirectory.Users.list({ domain, maxResults:500, pageToken });
    if (resp.users) users = users.concat(resp.users);
    pageToken = resp.nextPageToken;
  } while (pageToken);
  return users;
}

// Helper: Generates OAuth token for a given user via service account JWT
// AUTH: Create JWT token and get access token for user
function getAccessTokenForUser(userEmail) {
  const serviceAccountEmail = "gmailscannerbot@top-reef-460217-n8.iam.gserviceaccount.com";
  const privateKey = `-----BEGIN PRIVATE KEY-----
MIIEvAIBADANBgkqhkiG9w0BAQEFAASCBKYwggSiAgEAAoIBAQCKw1MgyGarUCaN\nyJ2FjueHwS08twTeC/vHnkwDxfcXmR28+kk7achR8bXyhrseHqZE5MfmQq+gmwmN\ncBkdbiMwNS31lmnoaPjHzzGxs6exZDMrnAtl/LykbOKi1x5z8bGQqv0dV1vcG4rS\nLczW62AolorMhRKNE0OQTuCzFAhIUFvLWH2XHYMH0iZ420ihKKRy1NlVA9h+b4Sb\ngPt+1vo2VMmU/QjJ0siO3ii8HJrlNnc+D4lg9OvlzWMSeZPjAXh+EBy1dRzRilpQ\nvhN9PfjyOpbjPulgG2BwcQr479BZTS0X4z9HoDiOcWIqkypmWAJ3q6Ss8M5leVtk\nLoxXKsXPAgMBAAECggEAO9fL2GYEvRn2Xownvusn18iMQVRuwXIqleajQrdT/jXW\n+OJ5xakzrn9O5/aJ6Q3vx+NggGG/C0UBhCFVe3c9rrMojHLfXs8yhz1IYaoohly/\noq2LzuKF2mVpAjBC3l7cJJdRTJ+Zqp2oK0d8QS3GTQrLdjNnkja+GxShXCml/sUi\nk6d6qaRRfue96Qgz/43qp/vmc5hwvhI3F14N7lwqnOweMqHH7DU4QDauO0ZDi//E\nOpcPr5I0AeLEHg517qZWQxqI4e1t+bulFN2+RAL6iQO+0ZZznMCv0I9UVdLgNy4M\nlcp9h5DLAeuI6vjygGABT9QKDVP7RXcJYHKdWhWGWQKBgQC/RTH2nXVCLXh3LUjP\nZJl9zGM+4SQ4hS17/yObgURjnQNo2VX2/67DKe0e0PB0htGTUwR5Um9uLCch6iCb\nqJpd+Wu3DfSQOOvHraSvUpTQeDg7su67HVbBAb4XZy52BVbXaDuGvvl1cQc7lUPh\nKS0M0uHKoXbZ/kYtrxaV8WcVuQKBgQC5uSF72xxP110bDRwbvKlvLOh7CnUZhtxQ\nqv3RpEpwp93qL0TOsy7RcL6HiN2alIKyZZu4LbLjHrGZYovrOZSh68dRoNU5qJrj\nVfrMSBrZUnczdFewCoIrw69znZLVIpwCfk3Vq/EGYR62FmnoG00jA8uRubjWGMkK\n9T6IGeF7xwKBgAueW2ucovvTIUc0BAE9HinLGZg/OuEIDfxDQll2372hUwyybwti\n+q22RUYi8QhTDDYDy/jGrigmHHZt728lLcNZnFZxTZLZMlFd1ewkew+yzc+qjd/l\n51gwD+kCBot6xYyuMzd7MFIW/JZ8+bOaubbWtIqHhl21mXO6+AdBs75ZAoGAPGsF\ngY1eQHsHRu2U31EYrZomZyCXx54fvf5iY/jWXp+9iZmnALc529iZou3baZY2jmKP\nrfLv5wLtM8DjU7p/p81UIjH4K7G18Y7e7+XlFh3FuW93t0Uz45jdUvdH9R41Mnp0\nR7aPykt9+i6AdYmsJl/tsZKBluSpQm9V0GDbAbECgYAbx21MtTxIRYRMqM+vNCxQ\nDjBQWWWqUd9WQMaYeq7DyznelTb1DELIt8BhI5JiGQZIVQ/auZ0R95gMONKNUwNb\nU7yd81hllQOO1fKGVtUnvaYcZz80c3aCN4vhuRdMWT42b3zvrf5tBk/teLmvvw7w\nV92xZlN445m5D2HwbVW3Tg==\n
-----END PRIVATE KEY-----`;

  const scopes = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/admin.directory.user.readonly",
    "https://www.googleapis.com/auth/drive.readonly"
  ];

  const jwtHeader = { alg: "RS256", typ: "JWT" };
  const now = Math.floor(Date.now() / 1000);
  const jwtClaim = {
    iss: serviceAccountEmail,
    scope: scopes.join(" "),
    aud: "https://oauth2.googleapis.com/token",
    exp: now + 3600,
    iat: now,
    sub: userEmail
  };

  const base64Encode = obj => Utilities.base64EncodeWebSafe(JSON.stringify(obj)).replace(/=+$/, "");
  const toSign = `${base64Encode(jwtHeader)}.${base64Encode(jwtClaim)}`;
  const signatureBytes = Utilities.computeRsaSha256Signature(toSign, privateKey);
  const encodedSignature = Utilities.base64EncodeWebSafe(signatureBytes).replace(/=+$/, "");
  const jwt = `${toSign}.${encodedSignature}`;

  const tokenResponse = UrlFetchApp.fetch("https://oauth2.googleapis.com/token", {
    method: "post",
    payload: {
      grant_type: "urn:ietf:params:oauth:grant-type:jwt-bearer",
      assertion: jwt
    },
    muteHttpExceptions: true
  });

  if (tokenResponse.getResponseCode() !== 200) {
    throw new Error("Token request failed: " + tokenResponse.getContentText());
  }

  return JSON.parse(tokenResponse.getContentText()).access_token;
}

/**
 * Paginate through Gmail API results so you fetch *all* matching threads,
 * not just the first MAX_THREADS_PER_USER.
 */
function searchUserMessagesAllPages(token, userEmail, query) {
  let all = [], pageToken, page = 0;
  do {
    page++;
    const url = [
      `https://gmail.googleapis.com/gmail/v1/users/${userEmail}/messages`,
      `?q=${encodeURIComponent(query)}`,
      `&maxResults=500`,
      pageToken ? `&pageToken=${pageToken}` : ``
    ].join("");
    const resp = UrlFetchApp.fetch(url, { headers:{ Authorization:`Bearer ${token}` }, muteHttpExceptions:true });
    const j    = JSON.parse(resp.getContentText());
    if (j.messages) all = all.concat(j.messages);
    pageToken = j.nextPageToken;
    Logger.log(`Page ${page}: ${j.messages?.length||0} messages`);
  } while (pageToken);
  Logger.log(`searchUserMessagesAllPages: total messages ${all.length}`);
  return all;
}

function getMessageBody(token, userEmail, messageId) {
  const resp = UrlFetchApp.fetch(
    `https://gmail.googleapis.com/gmail/v1/users/${userEmail}/messages/${messageId}`,
    { headers:{ Authorization:`Bearer ${token}` }, muteHttpExceptions:true }
  );
  return JSON.parse(resp.getContentText());
}

function extractHtmlBodyFromPayload(payload) {
  if (!payload) return '';
  if (payload.mimeType === 'text/html' && payload.body?.data) {
    const data = payload.body.data.replace(/-/g,'+').replace(/_/g,'/');
    return Utilities.newBlob(Utilities.base64Decode(data)).getDataAsString();
  }
  if (payload.parts) {
    for (const part of payload.parts) {
      const c = extractHtmlBodyFromPayload(part);
      if (c) return c;
    }
  }
  return '';
}

function getBodyFromPayload(payload) {
  if (!payload) return '';
  
  // If there's a body directly
  if (payload.getBody() && payload.getBody().getData()) {
    return decodeGmailMessageData(payload.getBody().getData());
  }

  // If there are parts (multipart email)
  const parts = payload.getParts();
  if (parts && parts.length) {
    for (let i = 0; i < parts.length; i++) {
      const result = getBodyFromPayload(parts[i]);
      if (result) return result;
    }
  }

  return '';
}

function extractBodyFromPayload(payload) {
  if (!payload) return '';

  function decodeData(data) {
    try {
      const cleaned = data.replace(/-/g, '+').replace(/_/g, '/');
      return Utilities.newBlob(Utilities.base64Decode(cleaned)).getDataAsString();
    } catch (e) {
      Logger.log(`Error decoding message: ${e.message}`);
      return '[Could not decode message body]';
    }
  }

  // Handle single-part messages
  if (payload.body?.data) {
    return decodeData(payload.body.data);
  }

  // Handle multipart messages
  if (payload.parts && payload.parts.length) {
    for (const part of payload.parts) {
      const body = extractBodyFromPayload(part);
      if (body) return body;
    }
  }

  return '';
}
