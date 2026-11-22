// Строгий проектный профиль: полная дата и время с секундой и обязательным смещением.
function validDate(value) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  if (!m) return false;
  const year = Number(m[1]), month = Number(m[2]), day = Number(m[3]);
  if (year < 1 || month < 1 || month > 12) return false;
  const leap = year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0);
  const lengths = [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];
  return day >= 1 && day <= lengths[month - 1];
}
function validDateTime(value) {
  const m = /^(\d{4}-\d{2}-\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.(\d+))?(Z|([+-])(\d{2}):(\d{2}))$/.exec(value);
  if (!m || !validDate(m[1])) return false;
  const hour = Number(m[2]), minute = Number(m[3]), second = Number(m[4]);
  return hour <= 23 && minute <= 59 && second <= 59 && (m[6] === 'Z' || (Number(m[8]) <= 23 && Number(m[9]) <= 59));
}
function addFormats(ajv) {
  ajv.addFormat('date', {type: 'string', validate: validDate});
  ajv.addFormat('date-time', {type: 'string', validate: validDateTime});
  ajv.addFormat('uuid', {type: 'string', validate: s => /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(s)});
}
module.exports = {addFormats, validDate, validDateTime};
