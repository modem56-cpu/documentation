function removeDuplicateFathomLinks() {
  const sheetName = "ezrah";
  const sheet = SpreadsheetApp.getActiveSpreadsheet().getSheetByName(sheetName);

  if (!sheet) {
    SpreadsheetApp.getUi().alert(`Sheet named "${sheetName}" not found.`);
    return;
  }

  const data = sheet.getDataRange().getValues();
  if (data.length < 2) return; // No data to process

  const header = data[0];
  const rows = data.slice(1);
  const fathomIndex = header.indexOf("FathomLink");

  if (fathomIndex === -1) {
    SpreadsheetApp.getUi().alert("FathomLink column not found.");
    return;
  }

  const seen = new Set();
  const filtered = rows.filter(row => {
    const link = row[fathomIndex];
    if (seen.has(link)) return false;
    seen.add(link);
    return true;
  });

  // Clear and write updated data
  sheet.clearContents();
  sheet.getRange(1, 1, 1, header.length).setValues([header]); // write header
  sheet.getRange(2, 1, filtered.length, header.length).setValues(filtered); // write unique rows
}
