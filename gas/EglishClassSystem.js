/***************************************** 
 * 開發測試時，務必要把 IN_TESTING 設為 true。
 * ***************************************/
const IN_TESTING = false;

// LINE Notify 發行存取權杖頁面：https://notify-api.line.me/

const LINE_NOTIFY_URL           = "https://notify-api.line.me/api/notify";        
const LINE_TOKEN_ME             = "Ro0OovOV6tIUS9Oke2DCjJbykbF1eNA1CpcchGbOpL2";  // 「我自己」的權杖
const LINE_TOKEN_TEST_GROUP     = "vMX6ekVwtP5tcj2yhDG78uY5BVIS7AFuJY74EdWRQ9z";  // 「測試群組」的權杖
const LINE_TOKEN_CLASS_GROUP    = "XaChlkThxjH9LVOs5wSnyy8XElXDwt3oYxeJRM5QAmY";  // 「英文課程群組」的權杖

const LINE_ID_TEST_GROUP    = "TEST_GROUP";
const LINE_ID_ELEM_GROUP    = "ELEM_GROUP";
const LINE_ID_JOUNIOR_GROUP = "JOUNIOR_GROUP";

const WEEK_DAY_SEQUENCE     = ["日", "一", "二", "三", "四", "五", "六"];       // 一般正常週幾的順序。

/************************************/
function lineMessage(id, message, msgList){
  if(IN_TESTING){ // 如果正在開發測試，所有訊息都傳到測試群組。
    id = LINE_ID_TEST_GROUP; 
    Logger.log("lineMessage(): IN_TESTING == true!");
  } 
  msgList.push({"id":id, "message":message });
}

function lineNotify(token, message){
  if(IN_TESTING){ // 如果正在開發測試，所有訊息都傳到測試群組。
    token = LINE_TOKEN_TEST_GROUP; 
    Logger.log("lineNotify(): IN_TESTING == true!");
  } 

  var options =
   {
     "method"  : "post",
     "payload" : {"message" : message},
     "headers" : {"Authorization" : "Bearer " + token}
   };
   UrlFetchApp.fetch(LINE_NOTIFY_URL, options);
}

function formatDate(date, format){
  return Utilities.formatDate(
    date, SpreadsheetApp.getActive().getSpreadsheetTimeZone(), format
  );
}

// 回傳 sheet 裡指定日期的 row index（找不到回傳 null）
function getDateRow(sheet, date){ 
  if(!sheet){
    Logger.log("getDateRow(): sheet is null");
    return null;
  }
  var cell = sheet.getRange("A1:A")
    .createTextFinder(formatDate(date, "M/d"))
    .matchEntireCell(true)
    .findNext();
  return cell ? cell.getRow() : null;
}

function lineGourpMessage(today, group, lineID, msgList){
  var sheet = SpreadsheetApp.getActiveSpreadsheet().getSheetByName(group);
  if(!sheet){
    Logger.log("lineGourpMessage(): 找不到工作表 " + group);
    return;
  }
  var row = getDateRow(sheet, today);
  if(!row){
    Logger.log("lineGourpMessage(): 工作表 " + group + " 找不到日期 " + formatDate(today, "M/d"));
    return;
  }
  var message = sheet.getRange(row, 3).getValue(); // 早上通知訊息內容
  
  if(message != ""){ 
    lineMessage(lineID, message, msgList);
  }
}

function lineNotifyMorningMessage(){
  var msgList = [];
  var today = new Date();

  //: 國小
  lineGourpMessage(today, ""+today.getFullYear(), LINE_ID_ELEM_GROUP, msgList);

  //: 國中
  lineGourpMessage(today, today.getFullYear()+"-國中", LINE_ID_JOUNIOR_GROUP, msgList);

  return msgList;
}

function getDateString(date){
  return formatDate(date, "M/d") + " (" + WEEK_DAY_SEQUENCE[date.getDay()] + ")";
}

function lineNotifyPractiseMessage(){
  var msgList = [];
  var today = new Date();
  var sheetName = "" + today.getFullYear();
  var sheet = SpreadsheetApp.getActiveSpreadsheet().getSheetByName(sheetName);
  if(!sheet){
    Logger.log("lineNotifyPractiseMessage(): 找不到工作表 " + sheetName);
    return msgList;
  }
  var row = getDateRow(sheet, today);
  if(!row){
    Logger.log("lineNotifyPractiseMessage(): 工作表 " + sheetName + " 找不到日期 " + formatDate(today, "M/d"));
    return msgList;
  }
  var content = sheet.getRange(row, 4).getValue(); // 晚上拼字練習內容

  if(content != ""){ 
    var finalDay = new Date(today.getFullYear(), today.getMonth(), today.getDate() + 2); // 兩天後截止練習。
    var message = getDateString(today) + "\n\n" + content + "\n\n練習截止時間：" + getDateString(finalDay) + " 23:59";
    // lineNotify(LINE_TOKEN_CLASS_GROUP, message);   
    lineMessage(LINE_ID_CLASS_GROUP, message, msgList);
  }
  return msgList;
}

/************************************/
function doGet(e) {
  var func = e.parameter.func;
  if(func == "lineNotifyMorningMessage"){
    return ContentService.createTextOutput(JSON.stringify(lineNotifyMorningMessage())).
      setMimeType(ContentService.MimeType.JSON);
  }
  else if(func == "lineNotifyPractiseMessage"){
    return ContentService.createTextOutput(JSON.stringify(lineNotifyPractiseMessage())).
      setMimeType(ContentService.MimeType.JSON);
  }
  else if(func == "sendNotifyEmail"){
    var subject = e.parameter.subject || "英文課程系統通知";
    var body = e.parameter.body || "";
    MailApp.sendEmail("huijou@gmail.com", subject, body);
    return ContentService.createTextOutput(JSON.stringify({"status": "sent"})).
      setMimeType(ContentService.MimeType.JSON);
  }
}
