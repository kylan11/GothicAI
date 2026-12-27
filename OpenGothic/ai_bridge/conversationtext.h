#pragma once

#include <cstdlib>
#include <string>

#include "game/gamehost.h"

namespace AiText {

inline const char* choose(const char* en, const char* pl, const char* ru) {
  static const auto language = []() -> std::string {
    if(const auto* lang = std::getenv("GAME_LANG"); lang && *lang)
      return lang;
    if(const auto* dub = std::getenv("GOTHIC_DUB_LANG"); dub && *dub)
      return dub;
    return std::string(GameHost::inst().defaultUiLocale());
    }();
  return language=="en" ? en : language=="pl" ? pl : ru;
  }

}
