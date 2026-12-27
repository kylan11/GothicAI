#if defined(TEMPEST_BUILD_VULKAN)
#include "vbuffer.h"

#include "vdevice.h"
#include "vdescriptorarray.h"
#include "vtexture.h"
#include "vaccelerationstructure.h"

#include <stdexcept>
#include <algorithm>

using namespace Tempest;
using namespace Tempest::Detail;

static VkDescriptorImageInfo imageBinding(AbstractGraphicsApi::Texture* texture, VkSampler sampler, uint32_t mipLevel) {
  auto* native = static_cast<VTexture*>(texture);
  assert(native==nullptr || native->nonUniqId==0);
  VkDescriptorImageInfo image{};
  image.imageLayout = native!=nullptr ? native->defaultLayout() : VK_IMAGE_LAYOUT_UNDEFINED;
  image.imageView   = native!=nullptr ? native->view(ComponentMapping(),mipLevel,false,false) : VK_NULL_HANDLE;
  image.sampler     = sampler;
  return image;
  }

static VkDescriptorBufferInfo bufferBinding(VDevice& dev, AbstractGraphicsApi::Buffer* buffer) {
  auto* native = static_cast<VBuffer*>(buffer);
  if(native==nullptr && !dev.props.hasRobustness2)
    return {dev.dummySsbo().impl, 0, 0};
  return {native!=nullptr ? native->impl : VK_NULL_HANDLE, 0, VK_WHOLE_SIZE};
  }

VDescriptorArray::VDescriptorArray(VDevice& dev, AbstractGraphicsApi::Texture** tex, size_t cnt, uint32_t mipLevel, const Sampler& smp)
  : VDescriptorArray(dev,tex,cnt,mipLevel) {
  sampler = dev.samplers.get(smp);
  for(auto& image : images)
    image.sampler = sampler;
  }

VDescriptorArray::VDescriptorArray(VDevice& dev, AbstractGraphicsApi::Texture** tex, size_t cnt, uint32_t mipLevel)
  : dev(dev), cnt(cnt), images(cnt), mipLevel(mipLevel), textureArray(true) {
  for(size_t i=0; i<cnt; ++i)
    images[i] = imageBinding(tex[i],sampler,mipLevel);
  }

VDescriptorArray::VDescriptorArray(VDevice& dev, AbstractGraphicsApi::Buffer** buf, size_t cnt)
  : dev(dev), cnt(cnt), storage(cnt) {
  for(size_t i=0; i<cnt; ++i) {
    storage[i] = bufferBinding(dev,buf[i]);
    if(buf[i]!=nullptr)
      nonUniqId |= static_cast<VBuffer*>(buf[i])->nonUniqId;
    }
  }

VDescriptorArray::~VDescriptorArray() {
  dev.descPool.notifyDestroy(this);
  }

size_t VDescriptorArray::size() const {
  return cnt;
  }

VkWriteDescriptorSet VDescriptorArray::write(VkDescriptorSet set, uint32_t binding, uint32_t first, uint32_t count) const {
  assert(first<=cnt && count<=cnt-first);
  VkWriteDescriptorSet w{};
  w.sType           = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET;
  w.dstSet          = set;
  w.dstBinding      = binding;
  w.dstArrayElement = first;
  w.descriptorCount = count;
  if(textureArray) {
    w.descriptorType = sampler!=VK_NULL_HANDLE ? VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER : VK_DESCRIPTOR_TYPE_SAMPLED_IMAGE;
    w.pImageInfo     = images.data()+first;
    } else {
    w.descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_BUFFER;
    w.pBufferInfo    = storage.data()+first;
    }
  return w;
  }

void VDescriptorArray::setTexture(size_t index, AbstractGraphicsApi::Texture* texture) {
  if(!textureArray)
    throw std::system_error(GraphicsErrc::UnsupportedExtension,"texture update of a buffer descriptor array");
  if(index>=cnt)
    throw std::out_of_range("descriptor array index");
  images[index] = imageBinding(texture,sampler,mipLevel);
  dev.descPool.notifyUpdate(*this,uint32_t(index));
  if(!textures.empty())
    textures[index] = AbstractGraphicsApi::PTexture(texture);
  }

template<class Resource, class Info, class Describe>
std::optional<size_t> VDescriptorArray::updateSlots(std::vector<DSharedPtr<Resource*>>& retained, Resource* const* src,
                                                    bool initialize, std::vector<Info>& infos, Describe describe) {
  if(initialize) {
    if(!retained.empty())
      return std::nullopt;
    retained.reserve(cnt);
    for(size_t i=0; i<cnt; ++i)
      retained.emplace_back(src[i]);
    return 0;
    }
  if(retained.size()!=cnt)
    return std::nullopt;

  std::vector<Info> values;
  std::vector<VPoolCache::Range> ranges;
  for(uint32_t i=0; i<cnt; ++i) {
    if(retained[i].handler==src[i])
      continue;
    if(ranges.empty() || ranges.back().first+ranges.back().count!=i)
      ranges.push_back({i,0});
    ++ranges.back().count;
    values.push_back(describe(src[i]));
    }
  if(values.empty())
    return 0;

  size_t offset = 0;
  for(const auto& range : ranges) {
    std::copy_n(values.data()+offset,range.count,infos.data()+range.first);
    offset += range.count;
    }
  dev.descPool.notifyUpdate(*this,ranges);
  for(const auto& range : ranges)
    for(uint32_t i=range.first; i<range.first+range.count; ++i)
      retained[i] = DSharedPtr<Resource*>(src[i]);
  return values.size();
  }

std::optional<size_t> VDescriptorArray::update(AbstractGraphicsApi::Texture* const* tex, size_t count, bool initialize) {
  if(!textureArray || count!=cnt)
    return std::nullopt;
  return updateSlots(textures,tex,initialize,images,[this](auto* value) { return imageBinding(value,sampler,mipLevel); });
  }

std::optional<size_t> VDescriptorArray::update(AbstractGraphicsApi::Buffer* const* buf, size_t count, bool initialize) {
  if(textureArray || count!=cnt)
    return std::nullopt;
  const auto changed = updateSlots(buffers,buf,initialize,storage,
                                   [this](auto* value) { return bufferBinding(dev,value); });
  if(changed && *changed!=0) {
    nonUniqId = NonUniqResId::I_None;
    for(size_t i=0; i<cnt; ++i)
      if(buf[i]!=nullptr)
        nonUniqId |= static_cast<VBuffer*>(buf[i])->nonUniqId;
    }
  return changed;
  }

VDescriptorHeapArray::VDescriptorHeapArray(VDevice& dev, AbstractGraphicsApi::Texture** tex, size_t cnt, uint32_t mipLevel)
  : VDescriptorHeapArray(dev, tex, cnt, mipLevel, nullptr){
  }

VDescriptorHeapArray::VDescriptorHeapArray(VDevice& dev, AbstractGraphicsApi::Texture** tex, size_t cnt, uint32_t mipLevel, const Sampler* sampler)
  : dev(dev), cnt(uint32_t(cnt)), mipLevel(mipLevel), textureArray(true) {
  //NOTE: no bindless storage image
  try {
    auto alloc = dev.descAlloc.alloc(tex, cnt, mipLevel);
    dPtrR = alloc.ptr;

    if(sampler!=nullptr) {
      dPtrS = dev.samplers.getH(*sampler);
      }

    nonUniqId = NonUniqResId::I_None;
    for(size_t i=0; i<cnt; ++i) {
      auto* bx = reinterpret_cast<VTexture*>(tex[i]);
      if(bx!=nullptr)
        nonUniqId |= bx->nonUniqId;
      }
    }
  catch(...) {
    clear();
    throw;
    }
  }

VDescriptorHeapArray::VDescriptorHeapArray(VDevice& dev, AbstractGraphicsApi::Buffer** buf, size_t cnt)
  : dev(dev), cnt(uint32_t(cnt)) {
  try {
    auto alloc = dev.descAlloc.alloc(buf, cnt);
    dPtrR = alloc.ptr;

    nonUniqId = NonUniqResId::I_None;
    for(size_t i=0; i<cnt; ++i) {
      auto* bx = reinterpret_cast<VBuffer*>(buf[i]);
      if(bx!=nullptr)
        nonUniqId |= bx->nonUniqId;
      }
    }
  catch(...) {
    clear();
    throw;
    }
  }

VDescriptorHeapArray::~VDescriptorHeapArray() {
  clear();
  }

void VDescriptorHeapArray::setTexture(size_t index, AbstractGraphicsApi::Texture* texture) {
  if(!textureArray)
    throw std::system_error(GraphicsErrc::UnsupportedExtension,"texture update of a buffer descriptor array");
  if(index>=cnt)
    throw std::out_of_range("descriptor array index");
  if(texture==nullptr)
    throw std::system_error(GraphicsErrc::UnsupportedExtension,"null texture update of a descriptor heap array");
  dev.descAlloc.set(dPtrR+uint32_t(index),texture,mipLevel);
  }

void VDescriptorHeapArray::clear() {
  dev.descAlloc.free(dPtrR, uint32_t(cnt));
  }

#endif
