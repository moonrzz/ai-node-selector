// BEGIN AI Node Selector Extension
// Subscription-agnostic Clash Verge Rev extension script.
// Supports both wrapping an existing `main(config, profileName)` and running standalone.
var FILTER_MODE = "auto"; // "auto" (residential if >=2 exist, else all overseas) | "residential" | "all"
var aiNodeSelectorPreviousMain = typeof main === "function" ? main : null;

function main(config, profileName) {
  var result = aiNodeSelectorPreviousMain
    ? aiNodeSelectorPreviousMain.call(this, config, profileName)
    : config;
  var google = "Google 稳定优选";
  var chatgpt = "ChatGPT 稳定优选";
  if (!result || !Array.isArray(result.rules) || !Array.isArray(result["proxy-groups"])) {
    return result;
  }
  if (
    result["proxy-groups"].some(function (group) {
      return group.name === google || group.name === chatgpt;
    })
  ) {
    return result;
  }

  var noticeRe = /^(?:剩余流量|距离下次重置|套餐到期|流量剩余|下次重置|剩余时间|订阅到期|到期时间|官网地址|官网|群组|频道|更新订阅|教程|Traffic|Expire|Reset|Official|Website|Notice)|(?:官网地址|官网|防失联|剩余流量|距离下次重置|套餐到期|订阅到期|到期时间|更新订阅|t\.me\/|https?:\/\/|traffic\s*remaining|expire\s*date)/i;
  var blockedRegionRe = /香港|hong[ -]*kong|🇭🇰|(?:^|[^a-z.])hk(?:$|[^a-z.])|澳门|澳門|macau|🇲🇴|俄罗斯|俄羅斯|russia|🇷🇺|(?:中国|中國|\bchina\b)(?!.*(?:台湾|臺灣|台灣|taiwan))/i;
  var allowedRegionRe = /台湾|臺灣|台灣|美国|美國|洛杉矶|洛杉磯|圣何塞|西雅图|纽约|芝加哥|达拉斯|硅谷|加拿大|温哥华|多伦多|英国|英國|伦敦|日本|东京|大阪|韩国|韓國|首尔|新加坡|狮城|澳大利亚|澳大利亞|澳洲|悉尼|新西兰|紐西蘭|德国|德國|法兰克福|法国|法國|巴黎|荷兰|荷蘭|阿姆斯特丹|菲律宾|菲律賓|马来西亚|馬來西亞|泰国|泰國|印度|印尼|越南|意大利|義大利|taiwan|taipei|kaohsiung|hinet|seednet|united\s*states|\busa\b|los\s*angeles|san\s*jose|seattle|silicon\s*valley|new\s*york|dallas|chicago|ashburn|miami|canada|toronto|vancouver|united\s*kingdom|london|japan|tokyo|osaka|korea|seoul|singapore|australia|sydney|germany|frankfurt|france|paris|netherlands|amsterdam|(?:^|[^a-z.])(?:tw|us|jp|kr|sg|ca|uk|gb|de|nl|au)(?:$|[^a-z.])|🇹🇼|🇺🇸|🇨🇦|🇬🇧|🇯🇵|🇰🇷|🇸🇬|🇦🇺|🇳🇿|🇩🇪|🇫🇷|🇳🇱|🇵🇭|🇲🇾|🇹🇭|🇮🇳|🇮🇩|🇻🇳|🇮🇹/i;
  var residentialRe = /家宽|家寬|家庭宽带|家庭寬帶|住宅宽带|住宅寬帶|\bisp\b|\bstatic\b|静态|靜態|\bresidential\b|\bhome(?:[ -]+(?:ip|isp|net|broadband|node)|[ -]*\d+)\b/i;
  var notResidentialRe = /非(?:家宽|家寬|住宅)/;

  var allNames = (result.proxies || [])
    .map(function (proxy) { return proxy && proxy.name; })
    .filter(function (node) { return typeof node === "string" && node.trim().length > 0; });

  var overseasNodes = allNames.filter(function (node) {
    var trimmed = node.replace(/^\s+/, "");
    return !noticeRe.test(trimmed) && !blockedRegionRe.test(node) && allowedRegionRe.test(node);
  });

  var residentialNodes = overseasNodes.filter(function (node) {
    return residentialRe.test(node) && !notResidentialRe.test(node);
  });

  var targetNodes =
    FILTER_MODE === "residential"
      ? residentialNodes
      : FILTER_MODE === "all"
      ? overseasNodes
      : residentialNodes.length >= 2
      ? residentialNodes
      : overseasNodes;

  // PASS resumes matching against the existing rules while the selector is off.
  result["proxy-groups"].push(
    { name: google, type: "select", proxies: ["PASS"].concat(targetNodes) },
    { name: chatgpt, type: "select", proxies: ["PASS"].concat(targetNodes) }
  );

  var googleSuffixes = [
    "google.com", "googleapis.com", "gstatic.com", "googleusercontent.com",
    "antigravity.google", "labs.google", "ai.google", "deepmind.google", "goog",
    "google.co.jp", "google.co.uk", "google.com.hk", "google.com.tw",
    "google.com.sg", "google.ca", "google.de", "google.fr", "google.com.au",
    "googlesource.com", "withgoogle.com"
  ];
  var chatgptSuffixes = [
    "chatgpt.com", "openai.com", "oaistatic.com", "oaiusercontent.com"
  ];
  var googleRules = googleSuffixes.map(function (suffix) {
    return "DOMAIN-SUFFIX," + suffix + "," + google;
  });
  var chatgptRules = chatgptSuffixes.map(function (suffix) {
    return "DOMAIN-SUFFIX," + suffix + "," + chatgpt;
  });
  result.rules = googleRules.concat(chatgptRules, result.rules);
  return result;
}
// END AI Node Selector Extension
