import catalog from "./catalog.json" with { type: "json" };

export const { seeds, regions, industries, initialScope } = catalog;
export const categories = ["Web", "Trademark", "Company", "Domain", "Social", "Language"];

export const outcomes = {
  Web: ["No relevant match found", "Potential conflict", "Unverified"],
  Trademark: ["No relevant match found", "Potential conflict", "Unverified"],
  Company: ["No relevant match found", "Potential conflict", "Unavailable", "Unverified"],
  Domain: ["Available", "Taken", "No registration record", "Unverified"],
  Social: ["Available", "Taken", "Unverified"],
  Language: ["Reviewed", "Potential concern", "Unverified"]
};

export function variants(name) {
  const swaps = new Map(Object.entries({A:"EI", E:"AI", I:"Y", O:"U", U:"O", V:"FW", F:"V", K:"CQ",
    C:"KS", S:"ZC", Z:"S", Y:"I", X:"KS", G:"J", J:"G", B:"P", D:"T", T:"D"}));
  const values = new Set();
  for (const [index, letter] of [...name].entries()) {
    for (const replacement of swaps.get(letter) || "") {
      values.add(name.slice(0, index) + replacement + name.slice(index + 1));
    }
  }
  for (let index = 1; index < name.length; index++) {
    values.add(name.slice(0, index - 1) + name[index] + name[index - 1] + name.slice(index + 1));
  }
  values.delete(name);
  return [...values];
}

export function checksFor(name, scope) {
  const checks = [];
  const google = query => "https://www.google.com/search?q=" + encodeURIComponent(query);
  const add = (category, key, label, source, hint, optional = false) => checks.push({category, key, label, source, hint, optional});
  add("Web", "web-exact", "Google · exact name", google('"' + name + '"'),
      "Search the quoted word, its uses as a brand, and unregistered commercial uses.");
  const sectors = scope.sectors === initialScope.sectors ? industries : scope.sectors.split(/[,\n]+/).map(term => term.trim()).filter(Boolean);
  sectors.forEach((industry, index) => add("Web", "web-" + index, industry,
    google('"' + name + '" ' + industry), "Review businesses and brands in this sector."));
  add("Web", "web-variants", "Google · spelling and sound variants",
      google(variants(name).slice(0, 8).map(term => '"' + term + '"').join(" OR ") || name),
      "Search the generated variants and add phonetic equivalents you identify.");
  add("Trademark", "tm-wipo", "WIPO Global Brand Database", "https://branddb.wipo.int/",
      "Search the word mark and variants. Record class, status, owner, and jurisdiction.");
  add("Trademark", "tm-madrid", "WIPO Madrid Monitor", "https://www3.wipo.int/madrid/monitor/en/",
      "Check international registrations and relevant designations.");
  for (const [region, ip, ipUrl, corp, corpUrl] of regions) {
    add("Trademark", "tm-" + region, region + " · " + ip, ipUrl,
        region === "Bangladesh" ? "Use DPDT search services and journals. Record coverage and any access limits."
          : "Search exact, variant and phonetic forms for related goods and services.");
    add("Company", "company-" + region, region + " · " + corp, corpUrl,
        region === "USA" ? "Record each state searched and its official source."
          : region === "Canada" ? "Record federal and relevant provincial searches separately."
          : region === "UAE" ? "Record the emirates and relevant free-zone registers covered."
          : "Search the base name and Group / Holdings forms. Record registry and scope.");
  }
  const extensions = scope.extensions.split(",").map(ext => ext.trim()).filter(Boolean);
  for (const ext of extensions) {
    const domain = name.toLowerCase() + "." + ext;
    add("Domain", domain, domain, "https://lookup.icann.org/en", ext === "com.au"
      ? "Check exact registration and confirm .com.au eligibility with a registrar."
      : "Check exact registration and confirm availability with a registrar.");
  }
  add("Company", "company-abn", "Australia · ABN Lookup",
    "https://abr.business.gov.au/Search/Results?SearchText=" + encodeURIComponent(name),
    "Review trading and entity names. Use ASIC for Australian name availability.", true);
  if (extensions.includes("com")) {
    const alternatives = [name.toLowerCase() + "group.com"];
    if (!extensions.includes("co")) alternatives.push(name.toLowerCase() + ".co");
    for (const domain of alternatives) {
      const source = domain.endsWith(".co") ? "https://registry.co/list-of-registrars/" : "https://lookup.icann.org/en";
      add("Domain", domain, domain + " (alternative)", source,
          "Optional fallback. Confirm availability and price with a registrar.", true);
    }
  }
  const handle = name.toLowerCase();
  for (const [platform, url] of [
    ["Instagram", "https://www.instagram.com/" + handle + "/"],
    ["Facebook", "https://www.facebook.com/" + handle],
    ["LinkedIn", "https://www.linkedin.com/company/" + handle + "/"],
    ["TikTok", "https://www.tiktok.com/@" + handle]
  ]) add("Social", platform, platform + " · " + handle, url,
    "Record existing use. A missing public page leaves availability unverified.");
  for (const language of scope.languages.split(",").map(term => term.trim()).filter(Boolean)) {
    add("Language", "lang-" + language, language, google(name + " meaning in " + language),
      "Check spelling, sound, transliteration, slang and sensitivities with a fluent reviewer.");
  }
  return checks;
}
