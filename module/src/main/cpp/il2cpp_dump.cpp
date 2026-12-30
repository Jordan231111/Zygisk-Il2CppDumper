#include "il2cpp_dump.h"
#include "core/binary.h"
#include "core/maps.h"
#include "core/output.h"
#include "core/runtime_layout.h"
#include "il2cpp-tabledefs.h"
#include "il2cpp_api.h"
#include "log.h"
#include "xdl.h"

#include <algorithm>
#include <array>
#include <chrono>
#include <cstring>
#include <limits>
#include <sys/stat.h>
#include <thread>
#include <unordered_map>
#include <vector>

namespace dumper {
namespace {
constexpr size_t kMaxAssemblies = 65536;
constexpr size_t kMaxClassesPerImage = 1000000;
constexpr size_t kMaxMembersPerClass = 65536;
constexpr size_t kMaxParameters = 4096;
constexpr size_t kMaxClassBytes = 16 * 1024 * 1024;
constexpr size_t kMaxImageNameBytes = 8 * 1024 * 1024;
constexpr size_t kMaxNameBytes = 65536;
constexpr size_t kMaxNameCacheBytes = 8 * 1024 * 1024;
constexpr size_t kMaxTypeCacheBytes = 32 * 1024 * 1024;
constexpr auto kDumpTimeout = std::chrono::minutes(5);
using Clock = std::chrono::steady_clock;

bool snapshot_assemblies(Il2CppApi& api, const Il2CppDomain* domain, const Memory& memory,
                         std::vector<const Il2CppAssembly*>& snapshot, std::string& error) {
    // Assembly loading can reallocate the runtime's borrowed array. Copy through
    // the kernel, then verify its address, count and contents before using it.
    for (unsigned attempt = 0; attempt < 3; ++attempt) {
        size_t count{};
        const auto** source = api.domain_get_assemblies(domain, &count);
        if (!source || count == 0 || count > kMaxAssemblies) {
            error = "invalid-assembly-count count=" + std::to_string(count);
            return false;
        }
        snapshot.resize(count);
        if (memory.read(reinterpret_cast<uintptr_t>(source), snapshot.data(),
                        count * sizeof(void*))) {
            size_t current_count{};
            const auto** current = api.domain_get_assemblies(domain, &current_count);
            if (current == source && current_count == count) {
                std::vector<const Il2CppAssembly*> verification(count);
                if (memory.read(reinterpret_cast<uintptr_t>(current), verification.data(),
                                count * sizeof(void*)) &&
                    verification == snapshot)
                    return true;
            }
        }
        if (attempt < 2)
            std::this_thread::sleep_for(std::chrono::milliseconds(10));
    }
    error = "assembly-array-unreadable-or-changing";
    return false;
}

using format::Text;
class Writer {
  public:
    Writer(Il2CppApi& api, AtomicOutput& output, uintptr_t base, unsigned format_seconds)
        : api_(api), output_(output), base_(base), maps_(Maps::read_self()),
          deadline_(Clock::now() +
                    std::min(std::chrono::seconds(format_seconds),
                             std::chrono::duration_cast<std::chrono::seconds>(kDumpTimeout))) {}

    format::Totals totals;
    std::string calibration_reason;
    size_t image_index{};

    bool readable_handle(const void* pointer) {
        if (!pointer)
            return false;
        const auto address = reinterpret_cast<uintptr_t>(pointer);
        // Runtime types remain opaque. Only check that the handle points into
        // readable storage before giving it back to an API that dereferences it.
        // Refresh once for newly committed runtime allocations.
        if (maps_.readable(address, 1))
            return true;
        maps_ = Maps::read_self();
        if (maps_.readable(address, 1))
            return true;
        error = "unreadable runtime handle";
        return false;
    }

    std::string name(const char* pointer) {
        if (!pointer) {
            ++totals.missing_names;
            return "<unknown>";
        }
        if (const auto found = names_.find(pointer); found != names_.end()) {
            ++totals.name_hits;
            return found->second;
        }
        auto result = memory_.string(reinterpret_cast<uintptr_t>(pointer), maps_, kMaxNameBytes);
        if (!result) {
            ++totals.unreadable_names;
            return "<invalid-name>";
        }
        if (format::escape_name(*result))
            ++totals.repaired_names;
        if (names_.size() < 65536 && result->size() <= kMaxNameCacheBytes - name_cache_bytes_) {
            name_cache_bytes_ += result->size();
            names_.emplace(pointer, *result);
        }
        return std::move(*result);
    }

    std::string qualified(Il2CppClass* klass, bool include_namespace,
                          std::string* declared_space = nullptr) {
        if (!readable_handle(klass))
            return "<unknown>";
        auto result = name(api_.class_get_name(klass));
        if (result.find('`') != std::string::npos)
            ++totals.incomplete_generics;
        // Preserve metadata arity, even when no concrete arguments are available.
        // Stop on cycles and missing parents. A parent class is not a declaring type.
        std::array<Il2CppClass*, 32> owners{};
        size_t depth = 0;
        while ((api_.class_get_flags(klass) & TYPE_ATTRIBUTE_VISIBILITY_MASK) >=
               TYPE_ATTRIBUTE_NESTED_PUBLIC) {
            auto* owner =
                api_.class_get_declaring_type ? api_.class_get_declaring_type(klass) : nullptr;
            if (!owner || depth == owners.size() || owner == klass ||
                std::find(owners.begin(), owners.begin() + depth, owner) !=
                    owners.begin() + depth) {
                ++totals.incomplete_owners;
                result = "<unknown>." + result;
                break;
            }
            if (!readable_handle(owner))
                return "<unknown>";
            owners[depth++] = klass;
            klass = owner;
            auto outer = name(api_.class_get_name(owner));
            if (outer.find('`') != std::string::npos)
                ++totals.incomplete_generics;
            result = outer + "." + result;
        }
        if (declared_space)
            *declared_space = name(api_.class_get_namespace(klass));
        if (include_namespace) {
            const auto space = name(api_.class_get_namespace(klass));
            if (!space.empty() && space != "<unknown>")
                result = space + "." + result;
        }
        return result;
    }

    std::string_view type_name(const Il2CppType* type) {
        if (!type) {
            ++totals.missing_types;
            return "<unknown>";
        }
        if (auto it = type_names_.find(type); it != type_names_.end()) {
            ++totals.type_hits;
            return it->second;
        }
        // Normalize compact runtime handles via Class::FromType. Never pass a
        // potentially compact handle to the raw private type-name formatter.
        if (!readable_handle(type))
            return "<unknown>";
        auto* klass = api_.class_from_type(type);
        if (!klass) {
            ++totals.missing_types;
            return "<unknown>";
        }
        auto result = qualified(klass, true);
        if (!result.empty() && result.back() == '&' && byref(type))
            result.pop_back();
        if (type_names_.size() >= 1000000 ||
            result.size() > kMaxTypeCacheBytes - type_cache_bytes_) {
            error = "runtime type cache limit exceeded";
            return "<type-limit>";
        }
        type_cache_bytes_ += result.size();
        return type_names_.emplace(type, std::move(result)).first->second;
    }

    bool byref(const Il2CppType* type) {
        if (!readable_handle(type))
            return false;
        if (api_.type_is_byref)
            return api_.type_is_byref(type);
        const auto incomplete = [&] {
            ++totals.missing_parameters;
            return false;
        };
        if (api_.type_get_object && api_.object_get_class && api_.class_get_method_from_name &&
            api_.runtime_invoke && api_.object_unbox) {
            auto* reflected = api_.type_get_object(type);
            if (!reflected)
                return incomplete();
            auto* klass = api_.object_get_class(reflected);
            if (!klass)
                return incomplete();
            const auto* getter = api_.class_get_method_from_name(klass, "get_IsByRef", 0);
            auto* boxed = invoke(getter, reflected, nullptr, "Type.IsByRef");
            if (!boxed)
                return incomplete();
            const auto result =
                memory_.read<uint8_t>(reinterpret_cast<uintptr_t>(api_.object_unbox(boxed)));
            if (!result || *result > 1)
                return incomplete();
            return *result == 1;
        }
        return incomplete();
    }

    Il2CppObject* invoke(const MethodInfo* method, void* instance, void** args, const char* stage) {
        if (!method || !api_.runtime_invoke) {
            error = std::string("missing reflection method: ") + stage;
            return nullptr;
        }
        Il2CppException* exception = nullptr;
        const auto* target = method;
        if (instance && api_.object_get_virtual_method) {
            if (const auto* resolved =
                    api_.object_get_virtual_method(static_cast<Il2CppObject*>(instance), method))
                target = resolved;
        }
        auto* value = api_.runtime_invoke(target, instance, args, &exception);
        if (exception) {
            error = std::string("managed exception in ") + stage;
            return nullptr;
        }
        return value;
    }

    void calibrate_method_layout() {
        const auto unavailable = [this](const char* reason) {
            calibration_reason = reason;
            LOGW("method_address_strategy=unavailable reason=%s", reason);
        };
        if (!api_.can_calibrate_methods()) {
            unavailable("calibration-APIs-absent");
            return;
        }
        auto* module = api_.class_from_name(api_.get_corlib(), "System.Reflection", "Module");
        if (!module) {
            unavailable("System.Reflection.Module-absent");
            return;
        }
        api_.runtime_class_init(module);
        std::optional<size_t> candidate;
        for (const char* field_name : {"FilterTypeName", "FilterTypeNameIgnoreCase"}) {
            auto* field = api_.class_get_field_from_name(module, field_name);
            if (!field || !(api_.field_get_flags(field) & FIELD_ATTRIBUTE_STATIC)) {
                unavailable("static-filter-field-absent");
                return;
            }
            const auto* field_type = api_.field_get_type(field);
            auto* field_class =
                readable_handle(field_type) ? api_.class_from_type(field_type) : nullptr;
            if (!readable_handle(field_class) || api_.class_is_valuetype(field_class)) {
                unavailable("filter-field-is-not-reference-type");
                return;
            }
            Il2CppObject* delegate = nullptr;
            api_.field_static_get_value(field, &delegate);
            if (!delegate) {
                unavailable("null-filter-delegate");
                return;
            }
            auto* klass = api_.object_get_class(delegate);
            if (!klass) {
                unavailable("delegate-class-absent");
                return;
            }
            auto* pointer_field = api_.class_get_field_from_name(klass, "method_ptr");
            auto* method_field = api_.class_get_field_from_name(klass, "method");
            if (!pointer_field || !method_field) {
                unavailable("delegate-fields-absent");
                return;
            }
            for (auto* item : {pointer_field, method_field}) {
                const auto field_name_type = type_name(api_.field_get_type(item));
                if (field_name_type != "System.IntPtr" && field_name_type != "System.UIntPtr") {
                    unavailable("delegate-field-is-not-pointer-sized");
                    return;
                }
            }
            uintptr_t pointer{}, method{};
            api_.field_get_value(delegate, pointer_field, &pointer);
            api_.field_get_value(delegate, method_field, &method);
            if (!pointer || !method ||
                !(maps_.executable(pointer) || api_.executable(pointer, maps_))) {
                unavailable("invalid-delegate-address");
                return;
            }
            std::optional<size_t> found;
            for (size_t offset = 0; offset < 8 * sizeof(uintptr_t); offset += sizeof(uintptr_t)) {
                const auto address = checked_add(untag_address(method), offset);
                if (!address) {
                    unavailable("method-address-overflow");
                    return;
                }
                const auto value = memory_.read<uintptr_t>(*address);
                if (value && *value == pointer) {
                    found = offset;
                    break;
                }
            }
            if (!found || (candidate && candidate != found)) {
                unavailable("unrecognized-or-inconsistent-method-layout");
                return;
            }
            candidate = found;
        }
        method_offset_ = candidate;
        LOGI("method_address_strategy=delegate-calibration offset=%zu", *method_offset_);
    }

    bool write_type(Il2CppClass* klass, const std::string& image) {
        if (!klass) {
            error = "null class returned by image enumeration";
            return false;
        }
        if (!readable_handle(klass))
            return false;
        if (Clock::now() >= deadline_) {
            error = "dump deadline exceeded";
            return false;
        }
        auto& out = buffer_;
        out.clear();
        std::string space;
        const auto label = qualified(klass, false, &space);
        out << "\n// Type ID: " << std::to_string(image_index) << "."
            << std::to_string(totals.classes) << "\n// Dll : " << image
            << "\n// Namespace: " << space << '\n';
        const auto flags = static_cast<uint32_t>(api_.class_get_flags(klass));
        const bool value_type = api_.class_is_valuetype(klass), is_enum = api_.class_is_enum(klass);
        if (flags & TYPE_ATTRIBUTE_SERIALIZABLE)
            out << "[Serializable]\n";
        switch (flags & TYPE_ATTRIBUTE_VISIBILITY_MASK) {
        case TYPE_ATTRIBUTE_PUBLIC:
        case TYPE_ATTRIBUTE_NESTED_PUBLIC:
            out << "public ";
            break;
        case TYPE_ATTRIBUTE_NESTED_PRIVATE:
            out << "private ";
            break;
        case TYPE_ATTRIBUTE_NESTED_FAMILY:
            out << "protected ";
            break;
        case TYPE_ATTRIBUTE_NESTED_FAM_AND_ASSEM:
            out << "private protected ";
            break;
        case TYPE_ATTRIBUTE_NESTED_FAM_OR_ASSEM:
            out << "protected internal ";
            break;
        default:
            out << "internal ";
        }
        if ((flags & TYPE_ATTRIBUTE_ABSTRACT) && (flags & TYPE_ATTRIBUTE_SEALED))
            out << "static ";
        else if (!(flags & TYPE_ATTRIBUTE_INTERFACE) && (flags & TYPE_ATTRIBUTE_ABSTRACT))
            out << "abstract ";
        else if (!value_type && !is_enum && (flags & TYPE_ATTRIBUTE_SEALED))
            out << "sealed ";
        out << ((flags & TYPE_ATTRIBUTE_INTERFACE) ? "interface "
                : is_enum                          ? "enum "
                : value_type                       ? "struct "
                                                   : "class ");
        out << label;
        if (is_enum) {
            const auto* underlying =
                api_.class_enum_basetype ? api_.class_enum_basetype(klass) : nullptr;
            if (underlying)
                out << " : " << type_name(underlying);
            else {
                out << " /* underlying type unavailable */";
                ++totals.missing_types;
            }
        }
        bool parent_written = false;
        auto* parent = api_.class_get_parent(klass);
        if (!value_type && !is_enum && parent) {
            if (!readable_handle(parent))
                return false;
            const auto parent_name = type_name(api_.class_get_type(parent));
            if (parent_name != "System.Object" && parent_name != "Object") {
                out << " : " << parent_name;
                parent_written = true;
            }
        }
        void* iterator = nullptr;
        size_t count = 0;
        while (auto* interface = api_.class_get_interfaces(klass, &iterator)) {
            if (!readable_handle(interface) || !check_output(out))
                return false;
            if (++count > kMaxMembersPerClass) {
                error = "interface iterator limit exceeded";
                return false;
            }
            out << (parent_written ? ", " : " : ") << type_name(api_.class_get_type(interface));
            parent_written = true;
        }
        out << "\n{\n\t// Fields\n";
        if (!fields(out, klass))
            return false;
        out << "\n\t// Properties\n";
        if (!properties(out, klass))
            return false;
        out << "\n\t// Methods\n";
        if (!methods(out, klass))
            return false;
        out << "}\n";
        if (!check_output(out))
            return false;
        if (!output_.write(out.view())) {
            error = output_.error();
            return false;
        }
        ++totals.classes;
        return true;
    }

    bool reflection_image(const Il2CppImage* image, const std::string& image_name) {
        auto* assembly_class =
            api_.class_from_name(api_.get_corlib(), "System.Reflection", "Assembly");
        if (!assembly_class) {
            error = "System.Reflection.Assembly unavailable";
            return false;
        }
        const MethodInfo* load = nullptr;
        void* iterator = nullptr;
        size_t count = 0;
        while (const auto* method = api_.class_get_methods(assembly_class, &iterator)) {
            if (++count > kMaxMembersPerClass) {
                error = "reflection method iterator limit exceeded";
                return false;
            }
            if (name(api_.method_get_name(method)) == "Load" &&
                api_.method_get_param_count(method) == 1 &&
                type_name(api_.method_get_param(method, 0)) == "System.String") {
                load = method;
                break;
            }
        }
        // Only display names are escaped. Managed lookup requires the original bytes.
        const auto original = memory_.string(
            reinterpret_cast<uintptr_t>(api_.image_get_name(image)), maps_, kMaxNameBytes);
        if (!original) {
            error = "unreadable reflection image name";
            return false;
        }
        auto display = *original;
        format::escape_name(display);
        if (display != image_name) {
            error = "changing reflection image name";
            return false;
        }
        auto simple_name = original->substr(0, original->rfind('.'));
        void* args[] = {api_.string_new(simple_name.c_str())};
        auto* assembly = invoke(load, nullptr, args, "Assembly.Load(string)");
        if (!assembly) {
            if (error.empty())
                error = "Assembly.Load returned null";
            return false;
        }
        auto* klass = api_.object_get_class(assembly);
        if (!klass) {
            error = "reflection assembly has no class";
            return false;
        }
        auto* types = invoke(api_.class_get_method_from_name(klass, "GetTypes", 0), assembly,
                             nullptr, "Assembly.GetTypes");
        if (!types) {
            if (error.empty())
                error = "Assembly.GetTypes returned null";
            return false;
        }
        auto* array_class = api_.object_get_class(types);
        if (!array_class) {
            error = "reflection array has no class";
            return false;
        }
        auto* enumerator = invoke(api_.class_get_method_from_name(array_class, "GetEnumerator", 0),
                                  types, nullptr, "Array.GetEnumerator");
        if (!enumerator) {
            if (error.empty())
                error = "Array.GetEnumerator returned null";
            return false;
        }
        auto* enum_class = api_.object_get_class(enumerator);
        if (!enum_class) {
            error = "enumerator has no class";
            return false;
        }
        const auto* move_next = api_.class_get_method_from_name(enum_class, "MoveNext", 0);
        const auto* current = api_.class_get_method_from_name(enum_class, "get_Current", 0);
        for (size_t index = 0; index <= kMaxClassesPerImage; ++index) {
            auto* boxed = invoke(move_next, enumerator, nullptr, "IEnumerator.MoveNext");
            if (!boxed) {
                if (error.empty())
                    error = "MoveNext returned null";
                return false;
            }
            const auto value =
                memory_.read<uint8_t>(reinterpret_cast<uintptr_t>(api_.object_unbox(boxed)));
            if (!value || *value > 1) {
                error = "invalid MoveNext boolean";
                return false;
            }
            if (*value == 0)
                return true;
            if (index == kMaxClassesPerImage)
                break;
            auto* type = invoke(current, enumerator, nullptr, "IEnumerator.Current");
            if (!type) {
                if (error.empty())
                    error = "IEnumerator.Current returned null";
                return false;
            }
            if (!write_type(
                    api_.class_from_system_type(reinterpret_cast<Il2CppReflectionType*>(type)),
                    image_name))
                return false;
        }
        error = "reflection class limit exceeded";
        return false;
    }

    std::string error;

  private:
    bool check_output(const Text& out) {
        if (!error.empty())
            return false;
        if (!out)
            error = "class output size limit exceeded";
        else if (Clock::now() >= deadline_)
            error = "dump deadline exceeded";
        return error.empty();
    }

    void constant(Text& out, FieldInfo* field, const Il2CppType* type, uint32_t flags) {
        auto unavailable = [&](std::string_view reason) {
            out << " /* value " << reason << " */";
            ++totals.unavailable_values;
        };
        if (!type || !api_.field_static_get_value || !(flags & FIELD_ATTRIBUTE_STATIC))
            return unavailable("unavailable");
        if (!readable_handle(type))
            return unavailable("unreadable");
        auto* declared = api_.class_from_type(type);
        if (!readable_handle(declared))
            return unavailable("unavailable");
        const bool enumeration = api_.class_is_enum(declared);
        if (enumeration)
            type = api_.class_enum_basetype ? api_.class_enum_basetype(declared) : nullptr;
        if (!type)
            return unavailable("unavailable");
        const auto label = type_name(type);
        constexpr std::array<std::string_view, 13> types{
            "System.SByte",  "System.Byte",   "System.Int16",  "System.UInt16", "System.Int32",
            "System.UInt32", "System.Int64",  "System.UInt64", "System.Char",   "System.Boolean",
            "System.Single", "System.Double", "System.String"};
        const auto end = enumeration ? types.begin() + 8 : types.end();
        if (std::find(types.begin(), end, label) == end)
            return unavailable("unsupported");
        // The enum API supplies the integral storage type directly. Ordinary
        // literals also need identity evidence. A user type can share a name
        // with a primitive but have a larger storage width.
        if (!enumeration) {
            auto* primitive =
                api_.class_from_name
                    ? api_.class_from_name(api_.get_corlib(), "System", label.data() + 7)
                    : nullptr;
            if (!primitive || primitive != declared)
                return unavailable("unavailable");
        }
        if (label == "System.String") {
            Il2CppString* value = nullptr;
            api_.field_static_get_value(field, &value);
            if (!value) {
                out << " = null";
                return;
            }
            if (!api_.string_length || !api_.string_chars)
                return unavailable("unavailable");
            const auto length = api_.string_length(value);
            if (length < 0 || static_cast<size_t>(length) > kMaxNameBytes)
                return unavailable("outside string budget");
            std::u16string units(static_cast<size_t>(length), u'\0');
            if (length && !memory_.read(reinterpret_cast<uintptr_t>(api_.string_chars(value)),
                                        units.data(), units.size() * sizeof(char16_t)))
                return unavailable("unreadable");
            out << " = " << format::quoted(units, '"');
            return;
        }
        alignas(uint64_t) std::array<std::byte, 8> bytes{};
        api_.field_static_get_value(field, bytes.data());
        const auto literal = format::number(label, bytes);
        if (literal.empty())
            return unavailable("invalid");
        out << " = " << literal;
    }

    bool fields(Text& out, Il2CppClass* klass) {
        void* iterator = nullptr;
        size_t count = 0;
        while (auto* field = api_.class_get_fields(klass, &iterator)) {
            if (!readable_handle(field) || !check_output(out))
                return false;
            if (++count > kMaxMembersPerClass) {
                error = "field iterator limit exceeded";
                return false;
            }
            const auto flags = static_cast<uint32_t>(api_.field_get_flags(field));
            out << '\t' << format::access(flags, false);
            if (flags & FIELD_ATTRIBUTE_LITERAL)
                out << "const ";
            else {
                if (flags & FIELD_ATTRIBUTE_STATIC)
                    out << "static ";
                if (flags & FIELD_ATTRIBUTE_INIT_ONLY)
                    out << "readonly ";
            }
            const auto* type = api_.field_get_type(field);
            out << type_name(type) << ' ' << name(api_.field_get_name(field));
            if (flags & FIELD_ATTRIBUTE_LITERAL)
                constant(out, field, type, flags);
            ++totals.fields;
            const auto offset = api_.field_get_offset(field);
            out << "; // ";
            if (offset == std::numeric_limits<size_t>::max())
                out << "-1 (thread static)";
            else {
                out << "0x";
                out.hex(offset);
            }
            out << '\n';
        }
        return true;
    }
    bool parameters(Text& out, const MethodInfo* method, uint32_t count) {
        for (uint32_t i = 0; i < count; ++i) {
            if (!check_output(out))
                return false;
            if (i)
                out << ", ";
            const auto* parameter = api_.method_get_param(method, i);
            const auto attrs = readable_handle(parameter) && api_.type_get_attrs
                                   ? api_.type_get_attrs(parameter)
                                   : 0;
            if (byref(parameter)) {
                const auto direction = attrs & (PARAM_ATTRIBUTE_IN | PARAM_ATTRIBUTE_OUT);
                out << (direction == PARAM_ATTRIBUTE_OUT  ? "out "
                        : direction == PARAM_ATTRIBUTE_IN ? "in "
                                                          : "ref ");
            } else {
                if (attrs & PARAM_ATTRIBUTE_IN)
                    out << "[In] ";
                if (attrs & PARAM_ATTRIBUTE_OUT)
                    out << "[Out] ";
            }
            out << type_name(parameter) << ' ' << name(api_.method_get_param_name(method, i));
            if (attrs & PARAM_ATTRIBUTE_HAS_DEFAULT) {
                out << " /* default unavailable */";
                ++totals.unavailable_values;
            } else if (attrs & PARAM_ATTRIBUTE_OPTIONAL)
                out << " /* optional */";
            if (!api_.type_get_attrs)
                ++totals.missing_parameters;
        }
        return true;
    }

    bool properties(Text& out, Il2CppClass* klass) {
        void* iterator = nullptr;
        size_t count = 0;
        while (const auto* property = api_.class_get_properties(klass, &iterator)) {
            if (!readable_handle(property) || !check_output(out))
                return false;
            if (++count > kMaxMembersPerClass) {
                error = "property iterator limit exceeded";
                return false;
            }
            ++totals.properties;
            auto* p = const_cast<PropertyInfo*>(property);
            auto* get = api_.property_get_get_method(p);
            auto* set = api_.property_get_set_method(p);
            auto label = name(api_.property_get_name(p));
            const auto ng = get ? api_.method_get_param_count(get) : 0;
            const auto ns = set ? api_.method_get_param_count(set) : 0;
            if (ng > kMaxParameters || ns > kMaxParameters) {
                error = ns > kMaxParameters ? "invalid setter parameter count"
                                            : "invalid getter parameter count";
                return false;
            }
            const auto* read = get ? api_.method_get_return_type(get) : nullptr;
            const auto* write = ns ? api_.method_get_param(set, ns - 1) : nullptr;
            if ((!get && !set) || (get && !read) || (set && !write)) {
                ++totals.incomplete_properties;
                out << "\t// Unknown property: " << label << '\n';
                continue;
            }
            uint32_t implementation{};
            const auto getter = get ? api_.method_get_flags(get, &implementation) : 0;
            const auto setter = set ? api_.method_get_flags(set, &implementation) : 0;
            const auto access = format::property_access(get, getter, set, setter);
            bool consistent = access.consistent;
            if (get && set) {
                const auto equal = [&](const Il2CppType* a, const Il2CppType* b) {
                    if (!readable_handle(a) || !readable_handle(b))
                        return false;
                    if (a == b)
                        return true;
                    auto* a_class = api_.class_from_type(a);
                    return a_class && a_class == api_.class_from_type(b) && byref(a) == byref(b);
                };
                consistent &= ng == ns - 1 && equal(read, write);
                for (uint32_t i = 0; consistent && i < ng; ++i) {
                    if (!check_output(out))
                        return false;
                    consistent =
                        equal(api_.method_get_param(get, i), api_.method_get_param(set, i));
                }
            }
            if (!consistent) {
                ++totals.incomplete_properties;
                out << "\t// Inconsistent property: " << label << '\n';
                continue;
            }
            out << '\t';
            format::modifiers(out, access.flags);
            const auto* type = get ? read : write;
            if (byref(type))
                out << "ref ";
            out << type_name(type) << ' ' << label;
            const auto indices = get ? ng : ns - 1;
            if (indices) {
                out << '[';
                if (!parameters(out, get ? get : set, indices))
                    return false;
                out << ']';
            }
            out << " { ";
            if (get)
                out << access.getter << "get; ";
            if (set)
                out << access.setter << "set; ";
            out << "}\n";
        }
        return true;
    }
    bool methods(Text& out, Il2CppClass* klass) {
        void* iterator = nullptr;
        std::vector<const MethodInfo*> methods;
        while (const auto* method = api_.class_get_methods(klass, &iterator)) {
            if (!readable_handle(method))
                return false;
            if (methods.size() >= kMaxMembersPerClass || Clock::now() >= deadline_) {
                error = methods.size() >= kMaxMembersPerClass ? "method iterator limit exceeded"
                                                              : "dump deadline exceeded";
                return false;
            }
            methods.push_back(method);
        }
        std::vector<uintptr_t> pointers(methods.size());
        if (method_offset_) {
            std::vector<uintptr_t> addresses;
            addresses.reserve(methods.size());
            for (const auto* method : methods)
                addresses.push_back(
                    checked_add(untag_address(reinterpret_cast<uintptr_t>(method)), *method_offset_)
                        .value_or(0));
            memory_.read_pointers(addresses, pointers);
        }
        for (size_t method_index = 0; method_index < methods.size(); ++method_index) {
            if (!check_output(out))
                return false;
            const auto* method = methods[method_index];
            const auto pointer = pointers[method_index];
            const bool va =
                pointer && (maps_.executable(pointer) || api_.executable(pointer, maps_));
            const bool rva = va && pointer >= base_ && same_module(pointer);
            totals.address(va, rva);
            out << "\t// RVA: ";
            if (rva) {
                out << "0x";
                out.hex(pointer - base_);
            } else
                out << "unavailable";
            out << " VA: 0x";
            out.hex(va ? pointer : 0);
            out << '\n';
            uint32_t implementation_flags{};
            const auto flags = api_.method_get_flags(method, &implementation_flags);
            out << '\t';
            format::modifiers(out, flags);
            if (implementation_flags) {
                out << "/* impl=0x";
                out.hex(implementation_flags);
                out << " */ ";
            }
            const auto* result = api_.method_get_return_type(method);
            if (byref(result))
                out << "ref ";
            out << type_name(result) << ' ' << name(api_.method_get_name(method)) << '(';
            const auto parameter_count = api_.method_get_param_count(method);
            if (parameter_count > kMaxParameters) {
                error = "invalid parameter count";
                return false;
            }
            if (!parameters(out, method, parameter_count))
                return false;
            const bool external =
                (flags & (METHOD_ATTRIBUTE_ABSTRACT | METHOD_ATTRIBUTE_PINVOKE_IMPL)) ||
                (implementation_flags & METHOD_IMPL_ATTRIBUTE_INTERNAL_CALL) ||
                (implementation_flags & METHOD_IMPL_ATTRIBUTE_CODE_TYPE_MASK) ==
                    METHOD_IMPL_ATTRIBUTE_NATIVE ||
                (implementation_flags & METHOD_IMPL_ATTRIBUTE_CODE_TYPE_MASK) ==
                    METHOD_IMPL_ATTRIBUTE_RUNTIME;
            out << (external ? ");\n" : ") { }\n");
            ++totals.methods;
        }
        return true;
    }
    bool same_module(uintptr_t address) const {
        return api_.module_image.contains(address, 1, elf::kExecute);
    }
    Text buffer_{kMaxClassBytes};
    Il2CppApi& api_;
    AtomicOutput& output_;
    uintptr_t base_{};
    Maps maps_;
    Memory memory_;
    std::unordered_map<const Il2CppType*, std::string> type_names_;
    std::unordered_map<const char*, std::string> names_;
    size_t name_cache_bytes_{}, type_cache_bytes_{};
    std::optional<size_t> method_offset_;
    Clock::time_point deadline_;
};
} // namespace

bool dump_runtime(void* handle, const std::string& data_directory, const DumpOptions& options,
                  Outcome* outcome) {
    if (outcome)
        *outcome = {};
    const auto failed = [&](const char* stage, const std::string& reason, bool timeout = false) {
        if (outcome) {
            outcome->state =
                timeout || reason == "dump deadline exceeded" ? State::TimedOut : State::Failed;
            outcome->stage = stage;
            outcome->reason = reason;
        }
        return false;
    };
    Il2CppApi api;
    std::string error;
    if (!api.load(handle, error, options.translated)) {
        LOGE("stage=resolve fatal=%s", error.c_str());
        return failed("resolve", error);
    }
    xdl_info_t info{};
    if (xdl_info(handle, XDL_DI_DLINFO, &info) != 0 || !info.dli_fbase) {
        LOGE("stage=resolve fatal=missing-load-bias");
        return failed("resolve", "missing-load-bias");
    }
    LOGI("module=%s load_bias=%p phdrs=%zu", info.dli_fname ? info.dli_fname : "<unknown>",
         info.dli_fbase, info.dlpi_phnum);
    const auto deadline = Clock::now() + std::chrono::seconds(options.timeout_seconds);
#if defined(__aarch64__)
    LOGI("stage=initialize readiness=validated-runtime-getters");
    Memory readiness_memory;
    unsigned stable_samples = 0;
    // Corlib can appear before the GC and domain are ready. Check the runtime
    // state across consecutive samples before querying the domain.
    do {
        const auto maps = Maps::read_self();
        const auto read_code = [&](uintptr_t address, void* target, size_t size) {
            return api.executable(address, maps, size) &&
                   readiness_memory.read(address, target, size);
        };
        const auto corlib =
            aarch64_pointer_getter(reinterpret_cast<uintptr_t>(api.get_corlib), read_code);
        const auto domain =
            aarch64_pointer_getter(reinterpret_cast<uintptr_t>(api.domain_get), read_code);
        const auto valid_global = [&](const std::optional<PointerGetter>& getter) {
            if (!getter)
                return false;
            auto address = getter->address;
            const auto* mapping = maps.find(address, sizeof(uintptr_t));
            if (!mapping || !mapping->readable || mapping->executable)
                return false;
            if (getter->base_offset) {
                const auto base = readiness_memory.read<uintptr_t>(address).value_or(0);
                const auto slot = checked_add(untag_address(base), *getter->base_offset);
                if (!base || !slot)
                    return false;
                address = *slot;
                mapping = maps.find(address, sizeof(uintptr_t));
                if (!mapping || !mapping->readable || mapping->executable)
                    return false;
            }
            const auto value =
                getter->indirect ? readiness_memory.read<uintptr_t>(address).value_or(0) : address;
            return value != 0 && maps.readable(value, sizeof(uintptr_t));
        };
        bool thread_ready = false;
        if (api.is_vm_thread) {
            const auto chain =
                aarch64_vm_thread_chain(reinterpret_cast<uintptr_t>(api.is_vm_thread), read_code);
            if (chain && maps.readable(chain->global, sizeof(uintptr_t))) {
                const auto owner = readiness_memory.read<uintptr_t>(chain->global).value_or(0);
                const auto field = checked_add(untag_address(owner), chain->offset);
                if (owner && field && maps.readable(*field, sizeof(uintptr_t))) {
                    const auto thread = readiness_memory.read<uintptr_t>(*field).value_or(0);
                    thread_ready = thread != 0 && maps.readable(thread, sizeof(uintptr_t));
                }
            }
        }
        // Some Unity releases create AppDomain lazily on the first query. The
        // validated VM-thread predicate provides an independent readiness gate.
        const bool corlib_ready = valid_global(corlib), domain_ready = valid_global(domain);
        if (corlib_ready && (domain_ready || thread_ready))
            ++stable_samples;
        else
            stable_samples = 0;
        if (stable_samples >= 2) {
            LOGI("stage=initialize ready corlib_GOT=%d domain_GOT=%d",
                 corlib->base_offset.has_value(), domain && domain->base_offset.has_value());
            break;
        }
        if (Clock::now() >= deadline) {
            LOGE("stage=initialize fatal=runtime-getters-unready-or-unsupported "
                 "corlib_profile=%d corlib_ready=%d domain_profile=%d domain_ready=%d "
                 "thread_ready=%d",
                 corlib.has_value(), corlib_ready, domain.has_value(), domain_ready, thread_ready);
            return failed("initialize", "runtime-getters-unready-or-unsupported", true);
        }
        std::this_thread::sleep_for(std::chrono::milliseconds(100));
    } while (true);
#else
    LOGI("stage=initialize readiness=corlib-settle");
    while (!api.get_corlib()) {
        if (Clock::now() >= deadline) {
            LOGE("stage=initialize fatal=corlib-timeout");
            return failed("initialize", "corlib-timeout", true);
        }
        std::this_thread::sleep_for(std::chrono::milliseconds(100));
    }
    std::this_thread::sleep_for(std::chrono::seconds(1));
#endif
    auto* domain = api.domain_get();
    if (!domain) {
        LOGE("stage=initialize fatal=null-domain");
        return failed("initialize", "null-domain");
    }
    auto* previous_thread = api.thread_current ? api.thread_current() : nullptr;
    auto* thread = previous_thread ? previous_thread : api.thread_attach(domain);
    if (!thread) {
        LOGE("stage=initialize fatal=thread-attach-failed");
        return failed("initialize", "thread-attach-failed");
    }
    struct Attachment {
        Il2CppApi& api;
        Il2CppThread* thread;
        bool owned;
        ~Attachment() {
            if (owned)
                api.thread_detach(thread);
        }
    } attachment{api, thread, previous_thread == nullptr};
    Memory memory;
    std::vector<const Il2CppAssembly*> snapshot;
    if (!snapshot_assemblies(api, domain, memory, snapshot, error)) {
        LOGE("stage=enumerate fatal=%s", error.c_str());
        return failed("enumerate", error);
    }
    const size_t count = snapshot.size();
    const std::string directory = data_directory + "/files";
    if (mkdir(directory.c_str(), 0700) != 0 && errno != EEXIST) {
        LOGE("stage=output fatal=mkdir-failed errno=%d", errno);
        return failed("output", "mkdir-failed");
    }
    const auto filename = output_filename(options.process);
    AtomicOutput output(directory, filename);
    if (!output.good()) {
        LOGE("stage=output fatal=%s", output.error().c_str());
        return failed("output", output.error());
    }
    const auto started = Clock::now();
    Writer writer(api, output, reinterpret_cast<uintptr_t>(info.dli_fbase), options.format_seconds);
    writer.calibrate_method_layout();
    if (!output.write(
            "// Zygisk-Il2CppDumper: live runtime API dump\n// Metadata and registrations are "
            "supplied by IL2CPP; no private metadata layout is assumed.\n")) {
        LOGE("stage=output fatal=%s", output.error().c_str());
        return failed("output", output.error());
    }
    if (filename.starts_with("dump-~")) {
        auto original = options.process;
        format::escape_name(original);
        if (!output.write("// Process: " + original + "\n")) {
            LOGE("stage=output fatal=%s", output.error().c_str());
            return failed("output", output.error());
        }
    }
    struct ImageSnapshot {
        const Il2CppImage* image;
        std::string name;
    };
    std::vector<ImageSnapshot> images;
    images.reserve(count);
    size_t image_name_bytes = 0;
    for (size_t i = 0; i < count; ++i) {
        if (!snapshot[i]) {
            LOGE("stage=enumerate fatal=null-assembly index=%zu", i);
            return failed("enumerate", "null-assembly");
        }
        const auto* image = api.assembly_get_image(snapshot[i]);
        if (!image) {
            LOGE("stage=enumerate fatal=null-image index=%zu", i);
            return failed("enumerate", "null-image");
        }
        auto image_name = writer.name(api.image_get_name(image));
        if (image_name.size() > kMaxImageNameBytes - image_name_bytes) {
            LOGE("stage=enumerate fatal=image-name-budget-exceeded");
            return failed("enumerate", "image-name-budget-exceeded");
        }
        image_name_bytes += image_name.size();
        images.push_back({image, std::move(image_name)});
        if (!output.write("// Image " + std::to_string(i) + ": " + images.back().name + "\n")) {
            LOGE("stage=output fatal=%s", output.error().c_str());
            return failed("output", output.error());
        }
    }
    const bool image_api = api.image_get_class && api.image_get_class_count;
    bool metadata_found = false;
    const auto metadata_maps = Maps::read_self();
    for (const auto& mapping : metadata_maps.entries()) {
        if (!mapping.readable || mapping.file_offset != 0 ||
            mapping.path.find("global-metadata.dat") == std::string::npos)
            continue;
        const auto header = memory.read<MetadataHeader>(mapping.begin);
        if (header && header->magic == 0xfab11bafU && header->version != 0) {
            LOGI("metadata_source=%s metadata_version=%u (header identification only)",
                 mapping.path.c_str(), header->version);
            metadata_found = true;
        }
    }
    if (!metadata_found)
        LOGI("metadata_source=runtime (no named metadata mapping)");
    LOGI("registrations=owned-by-runtime private-registration-layout=unused");
    LOGI("stage=dump strategy=%s assemblies=%zu", image_api ? "image-API" : "managed-reflection",
         count);
    for (size_t i = 0; i < images.size(); ++i) {
        const auto& entry = images[i];
        writer.image_index = i;
        const auto previous = writer.totals.classes;
        const auto* image = entry.image;
        const auto& image_name = entry.name;
        if (image_api) {
            const size_t class_count = api.image_get_class_count(image);
            if (class_count > kMaxClassesPerImage) {
                LOGE("stage=enumerate fatal=invalid-class-count count=%zu image=%s", class_count,
                     image_name.c_str());
                return failed("enumerate", "invalid-class-count");
            }
            if (options.verbose)
                LOGI("stage=image name=%s classes=%zu", image_name.c_str(), class_count);
            for (size_t index = 0; index < class_count; ++index) {
                if (!writer.write_type(const_cast<Il2CppClass*>(api.image_get_class(image, index)),
                                       image_name)) {
                    LOGE("stage=dump fatal=%s image=%s class_index=%zu", writer.error.c_str(),
                         image_name.c_str(), index);
                    return failed("dump", writer.error);
                }
            }
        } else if (!writer.reflection_image(image, image_name)) {
            LOGE("stage=reflection fatal=%s", writer.error.c_str());
            return failed("reflection", writer.error);
        }
        if (previous == writer.totals.classes)
            ++writer.totals.empty_images;
    }
    // Header-only output must not replace a previous successful export.
    if (writer.totals.classes == 0) {
        LOGE("stage=output fatal=no-classes");
        return failed("output", "no-classes");
    }
    if (!writer.error.empty()) {
        LOGE("stage=dump fatal=%s", writer.error.c_str());
        return failed("dump", writer.error);
    }
    const auto& totals = writer.totals;
    const auto summary = totals.summary();
    if (summary.empty() || !output.write("// Report: " + summary + "\n")) {
        const auto reason = summary.empty() ? "summary-format-failed" : output.error();
        LOGE("stage=output fatal=%s", reason.c_str());
        return failed("output", reason);
    }
    const auto before_publish = Clock::now();
    if (!output.commit()) {
        LOGE("stage=output fatal=%s", output.error().c_str());
        return failed("output", output.error());
    }
    const auto elapsed =
        std::chrono::duration_cast<std::chrono::milliseconds>(Clock::now() - started).count();
    LOGI("stage=timing format_ms=%lld publish_ms=%lld",
         static_cast<long long>(
             std::chrono::duration_cast<std::chrono::milliseconds>(before_publish - started)
                 .count()),
         static_cast<long long>(
             std::chrono::duration_cast<std::chrono::milliseconds>(Clock::now() - before_publish)
                 .count()));
    LOGI("stage=complete path=%s/%s %s bytes=%zu elapsed_ms=%lld "
         "unavailable_addresses=%zu invalid_names=%zu name_cache_hits=%zu type_cache_hits=%zu",
         directory.c_str(), filename.c_str(), summary.c_str(), output.bytes(),
         static_cast<long long>(elapsed), totals.missing_va, totals.unreadable_names,
         totals.name_hits, totals.type_hits);
    if (outcome) {
        outcome->stage = "complete";
        outcome->state = totals.warnings() ? State::Warnings : State::Complete;
        outcome->totals = totals;
        outcome->reason = writer.calibration_reason;
    }
    return true;
}
} // namespace dumper
