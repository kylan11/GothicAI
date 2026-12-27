#pragma once

#include "utils/codepage.h"

#include <string_view>

namespace NativeBaseCatalog {

struct Profile {
  std::string_view name;
  GothicText::Codepage textEncoding;
  std::string_view gameSha256;        // Canonical program record
  std::string_view menuSha256;        // Canonical program record
  std::string_view outputUnitSha256;  // Original OU.BIN / OU.DAT bytes
  std::string_view glyphsSha256 = {};
  std::string_view atlasSha256 = {};
  std::string_view voiceSha256 = {};
  };

inline constexpr Profile russian = {
  "gothic2-notr-ru",GothicText::Codepage::Windows1251,
   "a1918ecb7239b6f48cb98dda5e6ff7eb7ab8099085b3d7adec603c1431de641c",
   "a0f9f1552dbdd5e83587e5c1031b3ae5f734bb438dcd2bbb9aa7e45c045ce8a7",
   "ea5da72336c54d3abaaf90c960ef624b52c3950b69b52d2695e5ad982162d72b"
  };

inline constexpr Profile polish = {
  "gothic2-notr-pl",GothicText::Codepage::Windows1250,
   "ba64515104cd3c0d77e047c7ee2727d6c6ec423d9932e0071a8c9cc639cd6240",
   "262dfdb46c4ce3b6b40bb436ba9eab2896a51b177198835be7c36381966a3e15",
   "01d63fbb105a9dc25b387917de71f8866bbc87194022aed5eda9d90b69b7a5b6",
   "458bf561e851fc226f94b64cf9d8631a7df84c51a7af99eca58bca3984aebca4",
   "998a829bb938099d57b667829e64a618230f40631c689aa5bfeb5ca8640722a0",
   "7f007fd3a74f8b179bbddda88b91a68a4360c8a72d358a3aef79fc61db6cccce"
  };

inline constexpr Profile english = {
  "gothic2-notr-en",GothicText::Codepage::Windows1252,
   "03fbf779b9bd5b6546660b999144788aabe2d2d54cb74b8f8d2aff9762165c96",
   "fbb8e5508d3eeb3526a458db02f49efd314c1f0da450dfae4104911bb8e457f9",
   "cb972b70051ed12154254e998d6eb1015f7ea2f5c8377bd160bddb816a17ab13",
   "9e93f64097b6d303e1ccec15f84e2b92626993ae09628912223945b8dabd610d",
   "5c6effb80c64f9c7e8adbe6f72bab1a1c50a8d632c8d699285e3dd39c7284b69",
   "1b3e802c84a93ad65711579e9236ee3e688f58de87e1ea42e8e1a1091842ecb3"
  };

inline constexpr const Profile* profiles[] = {&russian,&polish,&english};

inline constexpr const Profile* gameProfile(std::string_view sha256) {
  for(const auto* profile : profiles)
    if(profile->gameSha256==sha256)
      return profile;
  return nullptr;
  }

inline constexpr const Profile* menuProfile(std::string_view sha256) {
  for(const auto* profile : profiles)
    if(profile->menuSha256==sha256)
      return profile;
  return nullptr;
  }

inline constexpr const Profile* outputUnitProfile(std::string_view sha256) {
  for(const auto* profile : profiles)
    if(profile->outputUnitSha256==sha256)
      return profile;
  return nullptr;
  }

// Existing Russian installations can replace OU independently of the two original DATs.
inline bool matchesOutputUnits(const Profile& profile, std::string_view sha256) {
  if(sha256.size()!=64 || sha256.find_first_not_of("0123456789abcdef")!=std::string_view::npos)
    return false;
  const auto* library=outputUnitProfile(sha256);
  return library==&profile || (!library && &profile==&russian);
  }

}
