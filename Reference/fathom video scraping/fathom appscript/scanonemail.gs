// Single-user Fathom link audit script
// Uses existing constants and helper functions from the main audit script

var TARGET_EMAIL = "ezrah@agapay.gives";
var SHEET_NAME = TARGET_EMAIL.split("@")[0];
var STATUS_SHEET_NAME = SHEET_NAME + "-status";

// <-- NEW: hard-code your start date here -->
var SCAN_START_DATE = new Date('2024-01-01T00:00:00');

function initializeSheets() {
  var ss = SpreadsheetApp.getActiveSpreadsheet();
  // create or clear user log sheet more efficiently
  var logSheet = ss.getSheetByName(SHEET_NAME);
  if (!logSheet) {
    logSheet = ss.insertSheet(SHEET_NAME);
  }
  logSheet.clearContents();
  // set headers in one batch
  logSheet.getRange(1, 1, 1, 8).setValues([
    ["Email", "FathomLink", "Event", "Sent Date", "Scan Timestamp", "Sender", "Recipients", "MsgID"]
  ]);

  // create or clear user status sheet more efficiently
  var statusSheet = ss.getSheetByName(STATUS_SHEET_NAME);
  if (!statusSheet) {
    statusSheet = ss.insertSheet(STATUS_SHEET_NAME);
  }
  statusSheet.clearContents();
  // set multiple rows of headers at once
  statusSheet.getRange(1, 1, 4, 2).setValues([
    ["Field", "Value"],
    ["Start Time", ""],
    ["Last Scan ID", ""],
    ["Last Scan Email", ""]
  ]);
}

function runSingleUserAudit() {
  var startTime = new Date();
  // <-- USE THE FIXED START DATE -->
  var since = SCAN_START_DATE;
  initializeSheets();
  scanUserMailbox(TARGET_EMAIL, since);
  writeStatusSummary(startTime);
  // you can still store the last scan date if you want:
  setLastScanDate(startTime);
  MailApp.sendEmail(
    Session.getEffectiveUser().getEmail(),
    'Fathom Audit Complete',
    'Scan of ' + TARGET_EMAIL + ' finished at ' + startTime.toLocaleString()
  );
}

function scanUserMailbox(email, sinceDate) {
  var token = getAccessTokenForUser(email);   // from main script
  var after = Utilities.formatDate(sinceDate, Session.getScriptTimeZone(), 'yyyy/MM/dd');
  var msgs = searchUserMessagesAllPages(token, email, 'fathom after:' + after); // from main script
  var sheet = SpreadsheetApp.getActiveSpreadsheet().getSheetByName(SHEET_NAME);

  for (var i = 0; i < msgs.length; i++) {
    var msg = msgs[i];
    var full = getMessageBody(token, email, msg.id);                // from main script
    var date = full.internalDate ? new Date(Number(full.internalDate)) : new Date();
    var body = extractHtmlBodyFromPayload(full.payload) || '';      // from main script
    var headers = full.payload.headers || [];
    var sender = (headers.find(function(h){return h.name==='From';})||{}).value || '';
    var recipients = headers
      .filter(function(h){return ['To','Cc','Bcc'].indexOf(h.name)>-1;})
      .map(function(h){return h.value;})
      .join(', ');
    var match;
    while ((match = FATHOM_LINK_PATTERN.exec(body)) !== null) {       // from main script
      sheet.appendRow([
        email,
        'https://fathom.video/calls/' + match[1],
        'Email',
        date,
        new Date(),
        sender,
        recipients,
        msg.id
      ]);
      setLastScanId('msg ' + msg.id, email);                       // from main script
    }
  }
}

function writeStatusSummary(startTime) {
  var statusSheet = SpreadsheetApp.getActiveSpreadsheet().getSheetByName(STATUS_SHEET_NAME);
  statusSheet.getRange(2, 2).setValue(startTime.toLocaleString());
  statusSheet.getRange(3, 2).setValue(getLastScanId());    // from main script
  statusSheet.getRange(4, 2).setValue(getLastScanEmail()); // from main script
}

// To run: simply execute runSingleUserAudit() in the Apps Script editor.
// Helper functions and constants (getAccessTokenForUser, searchUserMessagesAllPages,
// getMessageBody, extractHtmlBodyFromPayload, FATHOM_LINK_PATTERN, etc.)
// are all defined in the existing main script.
